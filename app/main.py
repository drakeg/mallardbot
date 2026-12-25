"""MallardBot: model-independent, self-hosted multi-agent assistant."""
import ipaddress
import asyncio
import difflib
import json
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, func, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from .db import SessionLocal, LOCK_BOOTSTRAP, exclusive, migrate, User, LoginSession, Provider, Agent, AgentMemory, Chat, Message, Setting, Audit, AgentTool, Run, ToolCall, Schedule, ScheduleJob, AgentHandoff, Connector, Notification, NotifyPref, now
from . import connectors, runner, scheduler, tools
from .proxy import EdgeConfig, EdgeMiddleware
from .security import decrypt, encrypt, hash_password, valid_password, new_session, token_hash

MAX_SCHEDULES = 20
EDGE = EdgeConfig.from_env()  # Invalid proxy settings stop startup.

@asynccontextmanager
async def lifespan(_):
    migrate()
    runner.recover()
    background = [asyncio.create_task(scheduler.loop()), asyncio.create_task(scheduler.deliver_loop())]
    yield
    for task in background: task.cancel()
    await runner.shutdown()

app = FastAPI(title="MallardBot", version="0.4.0", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(EdgeMiddleware, config=EDGE)
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
ATTEMPTS = defaultdict(deque)
COOKIE_NAME = "mallardbot_session"

class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=200)

class ProviderPayload(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    base_url: str = Field(max_length=500)
    api_key: str | None = Field(default=None, max_length=5000)
    enabled: bool = True

class AgentPayload(BaseModel):
    avatar: str | None = Field(default=None, pattern="^(mallard|developer|scout|planner|creative|guard|helper)$")
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=1500)
    instructions: str = Field(min_length=1, max_length=16000)
    provider_id: int
    model: str = Field(min_length=1, max_length=200)
    temperature: float = Field(default=0.7, ge=0, le=2)
    enabled: bool = True
    tools: list[str] | None = Field(default=None, max_length=50)  # None leaves existing grants unchanged
    handoffs: list[int] | None = Field(default=None, max_length=50)  # Agents this one may hand off to; None leaves them unchanged

class DecisionPayload(BaseModel):
    approve: bool
    allow_workspace: bool = False

class FilePayload(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=tools.MAX_FILE_BYTES)

class MessagePayload(BaseModel):
    content: str = Field(min_length=1, max_length=20000)

class MemoryPayload(BaseModel):
    content: str = Field(max_length=8000)

class ChatPayload(BaseModel):
    agent_id: int

class SchedulePayload(BaseModel):
    """Either every_minutes, or at_time with days (Monday is 0) in a named time zone."""
    name: str = Field(min_length=2, max_length=80)
    agent_id: int
    prompt: str = Field(min_length=1, max_length=20000)
    every_minutes: int | None = Field(default=None, ge=15, le=10080)
    at_time: str = Field(default="", pattern=r"^(([01][0-9]|2[0-3]):[0-5][0-9])?$")
    days: list[int] = Field(default=[], max_length=7)
    timezone: str = Field(default="UTC", max_length=64)
    enabled: bool = True

    @model_validator(mode="after")
    def check_timing(self):
        if bool(self.every_minutes) == bool(self.at_time) or bool(self.at_time) != bool(self.days):
            raise ValueError("Choose either an interval, or a time with at least one day")
        if any(d not in range(7) for d in self.days):
            raise ValueError("Days are 0 (Monday) to 6 (Sunday)")
        try:
            ZoneInfo(self.timezone)
        except (ValueError, KeyError, OSError):
            raise ValueError("Unknown time zone")
        return self

class ConnectorPayload(BaseModel):
    """Leave url, signing_secret or password empty when updating to keep the saved value."""
    name: str = Field(min_length=2, max_length=80)
    kind: str = Field(pattern=r"^(webhook|slack|discord|email)$")
    enabled: bool = True
    url: str = Field(default="", max_length=2000)
    signing_secret: str = Field(default="", max_length=500)
    host: str = Field(default="", max_length=253, pattern=r"^[A-Za-z0-9.:-]*$")
    port: int = Field(default=587, ge=1, le=65535)
    security: str = Field(default="starttls", pattern=r"^(starttls|tls|none)$")
    username: str = Field(default="", max_length=320)
    password: str = Field(default="", max_length=500)
    from_addr: str = Field(default="", max_length=320)
    to_addrs: list[str] = Field(default=[], max_length=20)

class NotifyPayload(BaseModel):
    connector_id: int | None

class ReadPayload(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=200)  # None marks everything read

class SettingsPayload(BaseModel):
    site_name: str = Field(min_length=2, max_length=80)
    accent_color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")

class UserPayload(Credentials):
    role: str = Field(default="member", pattern=r"^(member|admin)$")

class UserUpdate(BaseModel):
    role: str = Field(pattern=r"^(member|admin)$")
    enabled: bool

class ChangePassword(BaseModel):
    old_password: str
    new_password: str = Field(min_length=12, max_length=200)

def db_session():
    with SessionLocal() as db:
        yield db

def audit(db, actor, action, details=""):
    db.add(Audit(actor_id=actor, action=action, details=details[:1000]))

def fail(status, message):
    raise HTTPException(status, message)

def cookie_response(response, token, request):
    secure = EDGE.secure_cookie or request.url.scheme == "https"
    response.set_cookie(COOKIE_NAME, token, max_age=604800, httponly=True, secure=secure, samesite="strict", path="/")

def current_auth(request: Request, db: Session = Depends(db_session)):
    token = request.cookies.get(COOKIE_NAME, "")
    if not token:
        fail(401, "Sign in to continue")
    sess = db.scalar(select(LoginSession).where(LoginSession.token_hash == token_hash(token)))
    if not sess or sess.revoked or sess.expires_at <= now():
        fail(401, "Session expired. Sign in again.")
    user = db.get(User, sess.user_id)
    if not user or not user.enabled:
        fail(401, "Account unavailable")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("x-csrf-token") != sess.csrf_token:
            fail(403, "Request verification failed. Reload and try again.")
    return user, sess

def auth_admin(auth=Depends(current_auth)):
    user, sess = auth
    if user.role not in ("owner", "admin"):
        fail(403, "Administrator access required")
    return auth

def owner_only(auth=Depends(current_auth)):
    if auth[0].role != "owner":
        fail(403, "Owner access required")
    return auth

def user_json(u):
    return {"id": u.id, "username": u.username, "role": u.role, "enabled": u.enabled}

def provider_json(p):
    return {"id": p.id, "name": p.name, "base_url": p.base_url, "has_key": bool(p.encrypted_key), "enabled": p.enabled}

def grants(db):
    result = defaultdict(list)
    for g in db.scalars(select(AgentTool).order_by(AgentTool.tool)):
        result[g.agent_id].append(g.tool)
    return result

def handoff_ids(db):
    result = defaultdict(list)
    for h in db.scalars(select(AgentHandoff).order_by(AgentHandoff.target_id)):
        result[h.agent_id].append(h.target_id)
    return result

def agent_json(a, granted=(), handoffs=()):
    return {"id": a.id, "avatar": a.avatar, "tools": list(granted), "handoffs": list(handoffs), "name": a.name, "description": a.description, "instructions": a.instructions, "model": a.model, "provider_id": a.provider_id, "temperature": a.temperature, "enabled": a.enabled}

def validate_endpoint(url):
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ("", "/", "/v1", "/v1/"):
        fail(422, "Use an http(s) provider endpoint such as http://localhost:11434/v1 or https://host/v1")
    if u.scheme == "http":
        try:
            address = ipaddress.ip_address(u.hostname)
            allowed_nets = [ipaddress.ip_network(n) for n in
                ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")]
            private_address = any(address in subnet for subnet in allowed_nets)
        except ValueError:
            private_address = False
        if not private_address and u.hostname not in ("localhost", "host.docker.internal") and not u.hostname.endswith(".local"):
            fail(422, "Plain HTTP is restricted to loopback or private LAN models. Use HTTPS for remote servers.")
    return url.rstrip("/")

def chat_list(db, user):
    # Scheduled conversations are listed with their schedule instead.
    scheduled = select(ScheduleJob.chat_id).where(ScheduleJob.chat_id.is_not(None))
    return [{"id": c.id, "title": c.title, "agent_id": c.agent_id} for c in db.scalars(select(Chat).where(Chat.user_id == user.id, Chat.id.not_in(scheduled)).order_by(Chat.id.desc()))]

def public_settings(db):
    return {"site_name": (db.get(Setting, "site_name") or Setting(value="MallardBot")).value,
            "accent_color": (db.get(Setting, "accent_color") or Setting(value="#5bd5bd")).value}

@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))

@app.get("/healthz")
def health():
    return {"status": "ok"}

@app.get("/api/state")
def state(request: Request, db: Session = Depends(db_session)):
    claimed = db.scalar(select(func.count(User.id))) > 0
    base = {"claimed": claimed, "branding": public_settings(db), "user": None}
    token = request.cookies.get(COOKIE_NAME, "")
    if token:
        sess = db.scalar(select(LoginSession).where(LoginSession.token_hash == token_hash(token), LoginSession.revoked == False))
        user = db.get(User, sess.user_id) if sess and sess.expires_at > now() else None
        if user and user.enabled:
            base["user"] = user_json(user)
            base["csrf"] = sess.csrf_token
            granted, targets = grants(db), handoff_ids(db)
            pref = db.get(NotifyPref, user.id)
            base["notify_connector_id"] = pref.connector_id if pref else None
            base["agents"] = [agent_json(a, granted[a.id], targets[a.id]) for a in db.scalars(select(Agent).where(Agent.enabled == True).order_by(Agent.id)).all()]
            base["chats"] = chat_list(db, user)
    return base

@app.post("/api/bootstrap", status_code=201)
def bootstrap(payload: Credentials, request: Request, response: Response, db: Session = Depends(db_session)):
    # Atomic one-owner claim: the lock is held from before the count until commit.
    exclusive(db, LOCK_BOOTSTRAP)
    if db.scalar(select(func.count(User.id))) != 0:
        fail(409, "This installation has already been claimed")
    user = User(username=payload.username, password_hash=hash_password(payload.password), role="owner")
    db.add(user)
    db.flush()
    default_ollama = "http://host.docker.internal:11434/v1" if os.path.exists("/.dockerenv") else "http://127.0.0.1:11434/v1"
    db.add(Provider(name="Local Ollama", base_url=default_ollama))
    db.add(Setting(key="site_name", value="MallardBot"))
    db.add(Setting(key="accent_color", value="#5bd5bd"))
    token, h, csrf, expires = new_session()
    db.add(LoginSession(user_id=user.id, token_hash=h, csrf_token=csrf, expires_at=expires))
    audit(db, user.id, "installation.claimed")
    db.commit()
    cookie_response(response, token, request)
    return {"user": user_json(user)}

@app.post("/api/login")
def login(payload: Credentials, request: Request, response: Response, db: Session = Depends(db_session)):
    key = request.client.host if request.client else "unknown"
    bucket = ATTEMPTS[key]
    cutoff = time.monotonic() - 300
    while bucket and bucket[0] < cutoff: bucket.popleft()
    if len(bucket) >= 10:
        fail(429, "Too many attempts. Try again in five minutes.")
    user = db.scalar(select(User).where(User.username == payload.username))
    if not user or not user.enabled or not valid_password(payload.password, user.password_hash):
        bucket.append(time.monotonic())
        fail(401, "Incorrect username or password")
    bucket.clear()
    token, h, csrf, expires = new_session()
    db.add(LoginSession(user_id=user.id, token_hash=h, csrf_token=csrf, expires_at=expires))
    audit(db, user.id, "session.login")
    db.commit()
    cookie_response(response, token, request)
    return {"user": user_json(user)}

@app.post("/api/logout")
def logout(response: Response, auth=Depends(current_auth), db: Session = Depends(db_session)):
    auth[1].revoked = True
    audit(db, auth[0].id, "session.logout")
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}

@app.post("/api/profile/password")
def change_password(payload: ChangePassword, auth=Depends(current_auth), db: Session = Depends(db_session)):
    u = auth[0]
    if not valid_password(payload.old_password, u.password_hash):
        fail(403, "Current password is incorrect")
    u.password_hash = hash_password(payload.new_password)
    db.execute(delete(LoginSession).where(LoginSession.user_id == u.id, LoginSession.id != auth[1].id))
    audit(db, u.id, "profile.password.changed")
    db.commit()
    return {"ok": True}

@app.get("/api/providers")
def get_providers(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return [provider_json(p) for p in db.scalars(select(Provider).order_by(Provider.id)).all()]

@app.post("/api/providers", status_code=201)
def create_provider(payload: ProviderPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    p = Provider(name=payload.name, base_url=validate_endpoint(payload.base_url), encrypted_key=encrypt(payload.api_key or ""), enabled=payload.enabled)
    db.add(p); db.flush(); audit(db, auth[0].id, "provider.created", str(p.id)); db.commit()
    return provider_json(p)

@app.put("/api/providers/{provider_id}")
def update_provider(provider_id: int, payload: ProviderPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    p = db.get(Provider, provider_id)
    if not p: fail(404, "Provider not found")
    p.name = payload.name; p.base_url = validate_endpoint(payload.base_url); p.enabled = payload.enabled
    if payload.api_key is not None:
        p.encrypted_key = encrypt(payload.api_key)
    audit(db, auth[0].id, "provider.updated", str(p.id)); db.commit()
    return provider_json(p)

@app.delete("/api/providers/{provider_id}")
def delete_provider(provider_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    p = db.get(Provider, provider_id)
    if not p: fail(404, "Provider not found")
    if db.scalar(select(func.count(Agent.id)).where(Agent.provider_id == p.id)):
        fail(409, "Reassign or remove agents using this provider first")
    db.delete(p); audit(db, auth[0].id, "provider.deleted", str(provider_id)); db.commit()
    return {"ok": True}

@app.get("/api/providers/{provider_id}/models")
async def models(provider_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    p = db.get(Provider, provider_id)
    if not p or not p.enabled: fail(404, "Provider unavailable")
    headers = {"Authorization": f"Bearer {decrypt(p.encrypted_key)}"} if p.encrypted_key else {}
    try:
        async with httpx.AsyncClient(timeout=12, trust_env=False, follow_redirects=False) as client:
            r = await client.get(p.base_url + "/models", headers=headers)
            if r.status_code in (401, 403):
                fail(502, "Model server rejected credentials. Check the saved API key.")
            if r.status_code in (404, 405, 501):
                fail(502, "Model listing is not supported. Enter the model identifier manually.")
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                fail(502, "Model server returned an unsupported model list. Enter the model identifier manually.")
            return {"models": sorted({m["id"] for m in data["data"] if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"].strip()})}
    except httpx.TimeoutException:
        fail(502, "Model server timed out. Check its load and network connection, then retry.")
    except (httpx.HTTPError, ValueError):
        fail(502, "Model server unavailable. Confirm its address and that it is running.")

@app.get("/api/agents")
def get_agents(auth=Depends(current_auth), db: Session = Depends(db_session)):
    granted, targets = grants(db), handoff_ids(db)
    return [agent_json(a, granted[a.id], targets[a.id]) for a in db.scalars(select(Agent).order_by(Agent.id)).all()]

@app.get("/api/agents/{agent_id}/memory")
def get_memory(agent_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    if not db.get(Agent, agent_id): fail(404, "Agent not found")
    row = db.get(AgentMemory, (auth[0].id, agent_id))
    return {"content": row.content if row else ""}

@app.put("/api/agents/{agent_id}/memory")
def save_memory(agent_id: int, payload: MemoryPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    exclusive(db, LOCK_BOOTSTRAP)
    if not db.get(Agent, agent_id): fail(404, "Agent not found")
    key = (auth[0].id, agent_id)
    row = db.get(AgentMemory, key)
    content = payload.content.strip()
    if content:
        if row: row.content = content
        else: db.add(AgentMemory(user_id=key[0], agent_id=key[1], content=content))
    elif row: db.delete(row)
    audit(db, key[0], "memory.updated" if content else "memory.cleared", f"agent={agent_id}")
    db.commit()
    return {"content": content}

@app.get("/api/tools")
def get_tools(auth=Depends(current_auth)):
    return [{"name": t.name, "label": t.label, "description": t.description, "needs_approval": t.needs_approval} for t in tools.REGISTRY.values()]

def set_grants(db, actor, agent_id, names):
    if names is not None:
        if any(n not in tools.REGISTRY for n in names): fail(422, "Unknown tool")
        db.execute(delete(AgentTool).where(AgentTool.agent_id == agent_id))
        for n in sorted(set(names)): db.add(AgentTool(agent_id=agent_id, tool=n))
        audit(db, actor, "agent.tools.set", f"agent={agent_id} tools={','.join(sorted(set(names))) or 'none'}")
    db.flush()
    return db.scalars(select(AgentTool.tool).where(AgentTool.agent_id == agent_id).order_by(AgentTool.tool)).all()

def set_handoffs(db, actor, agent_id, targets):
    if targets is not None:
        targets = sorted(set(targets) - {agent_id})
        if len(db.scalars(select(Agent.id).where(Agent.id.in_(targets))).all()) != len(targets): fail(422, "Unknown handoff agent")
        db.execute(delete(AgentHandoff).where(AgentHandoff.agent_id == agent_id))
        for t in targets: db.add(AgentHandoff(agent_id=agent_id, target_id=t))
        audit(db, actor, "agent.handoffs.set", f"agent={agent_id} targets={','.join(map(str, targets)) or 'none'}")
    db.flush()
    return db.scalars(select(AgentHandoff.target_id).where(AgentHandoff.agent_id == agent_id).order_by(AgentHandoff.target_id)).all()

@app.post("/api/agents", status_code=201)
def create_agent(payload: AgentPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    if not db.get(Provider, payload.provider_id): fail(422, "Provider not found")
    a = Agent(**payload.model_dump(exclude={"tools", "handoffs"}, exclude_none=True))
    db.add(a); db.flush(); granted = set_grants(db, auth[0].id, a.id, payload.tools); targets = set_handoffs(db, auth[0].id, a.id, payload.handoffs)
    audit(db, auth[0].id, "agent.created", str(a.id)); db.commit()
    return agent_json(a, granted, targets)

@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: int, payload: AgentPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    a = db.get(Agent, agent_id)
    if not a: fail(404, "Agent not found")
    if not db.get(Provider, payload.provider_id): fail(422, "Provider not found")
    for k,v in payload.model_dump(exclude={"tools", "handoffs"}, exclude_none=True).items(): setattr(a,k,v)
    db.execute(update(Chat).where(Chat.agent_id == a.id).values(workspace_auto_tools=""))  # Agent/model changes require fresh consent.
    granted = set_grants(db, auth[0].id, a.id, payload.tools); targets = set_handoffs(db, auth[0].id, a.id, payload.handoffs)
    audit(db, auth[0].id, "agent.updated", str(a.id)); db.commit()
    return agent_json(a, granted, targets)

@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    a = db.get(Agent, agent_id)
    if not a: fail(404, "Agent not found")
    if db.scalar(select(func.count(Chat.id)).where(Chat.agent_id == a.id)):
        fail(409, "Agent has conversations. Disable it instead to preserve history.")
    if db.scalar(select(func.count(Schedule.id)).where(Schedule.agent_id == a.id)):
        fail(409, "Agent is used by a schedule. Disable it instead.")
    db.execute(delete(AgentTool).where(AgentTool.agent_id == a.id))
    db.execute(delete(AgentHandoff).where((AgentHandoff.agent_id == a.id) | (AgentHandoff.target_id == a.id)))
    db.delete(a); audit(db, auth[0].id, "agent.deleted", str(agent_id)); db.commit()
    return {"ok": True}

@app.get("/api/chats")
def get_chats(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return chat_list(db, auth[0])

@app.post("/api/chats", status_code=201)
def create_chat(payload: ChatPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    a = db.get(Agent, payload.agent_id)
    if not a or not a.enabled: fail(422, "Choose an active agent")
    c = Chat(user_id=auth[0].id, agent_id=a.id)
    db.add(c); db.commit()
    return {"id": c.id, "agent_id": c.agent_id, "title": c.title}

def own_chat(db, chat_id, user_id):
    c = db.get(Chat, chat_id)
    if not c or c.user_id != user_id: fail(404, "Conversation not found")
    return c

def last_run(db, chat_id):
    return db.scalar(select(Run).where(Run.chat_id == chat_id).order_by(Run.id.desc()).limit(1))

def call_json(t, user_id):
    arguments = json.loads(t.arguments)
    note, preview = "", ""
    if t.tool == "write_file":
        note = "Create or replace a text file in your private workspace."
        if t.status == "pending":
            try:
                target = tools.safe_path(user_id, arguments["path"])
                new = arguments["content"]
                if target.exists():
                    note = f"This replaces an existing file. Proposed size: {len(new.encode('utf-8')):,} bytes."
                    old = tools.read_file(user_id, arguments["path"])
                    if len(old) + len(new) <= 100_000 and old.count("\n") + new.count("\n") <= 5000:
                        diff = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), fromfile="Current file", tofile="Proposed file", lineterm=""))
                        preview = diff[:12000] + ("\n… diff truncated; see full proposed content above." if len(diff) > 12000 else "") if diff else "No textual changes."
                    else:
                        preview = "File too large for a diff preview. Review the full proposed content."
                else:
                    note = f"Creates a new file in your private workspace ({len(new.encode('utf-8')):,} bytes)."
            except (tools.ToolError, KeyError, OSError, UnicodeError, TypeError):
                preview = "Cannot preview this path or file. Review the proposed arguments."
    if t.tool == "git_clone":
        note = "Downloads a public repository into your private workspace. No code is run."
        try:
            canonical, destination = tools.repo_location(arguments["url"])
            note += f" Source: {canonical}. Destination: {destination}. Shallow default-branch clone, no submodules; existing folders are never overwritten."
        except (tools.ToolError, KeyError, TypeError):
            note += " Invalid or unsupported repository URL."
    if t.tool == "git_remove": note = "Permanently deletes this local clone and any local changes. The remote repository is unchanged."
    if t.tool == "fetch_url": note = "Makes an external web request to the exact URL shown. Review the URL for sensitive information."
    if t.tool == "send_message": note = "Sends the exact subject and message below to the configured external destination. This cannot be undone."
    if t.tool == "read_file": note = "Reads a text file from your private workspace; does not modify it."
    if t.tool == "list_files": note = "Lists files in your private workspace; does not modify them."
    return {"id": t.id, "tool": t.tool, "arguments": arguments, "status": t.status, "result": t.result,
            "note": note, "preview": preview, "scope_approved": t.scope_approved,
            "can_allow_workspace": t.tool in tools.WORKSPACE_AUTO_TOOLS}

@app.get("/api/chats/{chat_id}")
def read_chat(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    c = own_chat(db, chat_id, auth[0].id)
    messages = db.scalars(select(Message).where(Message.chat_id == c.id).order_by(Message.id)).all()
    calls = defaultdict(list)
    for t in db.scalars(select(ToolCall).where(ToolCall.chat_id == c.id).order_by(ToolCall.id)):
        calls[t.message_id].append(call_json(t, auth[0].id))
    run = last_run(db, c.id)
    return {"id": c.id, "title": c.title, "agent_id": c.agent_id,
            "workspace_auto_tools": sorted(runner.scoped_tools(c)),
            "run": {"status": run.status, "error": run.error} if run else None,
            "messages": [{"id": m.id, "role": m.role, "content": m.content, "agent_name": m.agent_name, "tool_calls": calls[m.id]} for m in messages]}

@app.delete("/api/chats/{chat_id}")
async def delete_chat(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    c = own_chat(db, chat_id, auth[0].id)
    run = last_run(db, c.id)
    if run and run.status in ("running", "awaiting_approval"):
        db.rollback()  # Release the read snapshot while the run records its final state.
        await runner.cancel(run.id)
        c = own_chat(db, chat_id, auth[0].id)
    runner.delete_chat_rows(db, c.id); db.commit()
    return {"ok": True}

def begin_run(db, chat, user, content=None):
    try:
        run = runner.open_run(db, chat, user, content)
    except runner.Rejected as exc:
        db.rollback()
        fail(exc.status, str(exc))
    db.commit()
    return runner.start(run.id, chat.id, user.id)

def stream(handle):
    return StreamingResponse(handle.events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

@app.post("/api/chats/{chat_id}/stream")
async def stream_message(chat_id: int, payload: MessagePayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    return stream(begin_run(db, own_chat(db, chat_id, auth[0].id), auth[0], payload.content))

@app.post("/api/chats/{chat_id}/retry")
async def retry_message(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    return stream(begin_run(db, own_chat(db, chat_id, auth[0].id), auth[0]))

@app.post("/api/chats/{chat_id}/messages")
async def chat_message(chat_id: int, payload: MessagePayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    """Non-streaming variant for API clients."""
    handle = begin_run(db, own_chat(db, chat_id, auth[0].id), auth[0], payload.content)
    async for line in handle.events():
        event = json.loads(line)
    if event["status"] == "error":
        fail(502, event["error"])
    newest = db.scalar(select(Message).where(Message.chat_id == chat_id).order_by(Message.id.desc()).limit(1))
    return {"role": "assistant", "content": newest.content if newest and newest.role == "assistant" else "", "status": event["status"]}

@app.post("/api/chats/{chat_id}/cancel")
async def cancel_run(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    c = own_chat(db, chat_id, auth[0].id)
    run = last_run(db, c.id)
    if not run or run.status not in ("running", "awaiting_approval"):
        fail(409, "Nothing is in progress")
    db.rollback()
    await runner.cancel(run.id)
    audit(db, auth[0].id, "run.cancelled", f"run={run.id} chat={chat_id}")
    db.commit()
    return {"ok": True}

@app.post("/api/tool-calls/{call_id}/decision")
async def decide_tool_call(call_id: int, payload: DecisionPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    call = db.get(ToolCall, call_id)
    if not call: fail(404, "Request not found")
    c = own_chat(db, call.chat_id, auth[0].id)
    if payload.allow_workspace:
        if not payload.approve or call.tool not in tools.WORKSPACE_AUTO_TOOLS:
            fail(422, "Only workspace clone and write requests support conversation approval")
        allowed = tools.WORKSPACE_AUTO_TOOLS.intersection(runner._granted(db, c.agent_id))
        if call.tool not in allowed: fail(409, "This tool is no longer granted")
        if call.status != "pending": fail(409, "This request was already decided")
        run = last_run(db, c.id)
        if not run or run.id != call.run_id or run.status != "awaiting_approval":
            fail(409, "This conversation is not waiting for approval")
        c.workspace_auto_tools = ",".join(sorted(allowed))
        # Approve all eligible pending requests from this run, not other action types.
        pending = db.scalars(select(ToolCall).where(ToolCall.run_id == run.id, ToolCall.status == "pending", ToolCall.tool.in_(allowed))).all()
        for item in pending:
            item.status, item.scope_approved = "approved", True
            audit(db, auth[0].id, "tool.scope_approved", f"{item.tool} call={item.id} chat={c.id}")
        audit(db, auth[0].id, "chat.workspace_allowed", f"chat={c.id} tools={c.workspace_auto_tools}")
        db.commit()
        return {"remaining": db.scalar(select(func.count(ToolCall.id)).where(ToolCall.run_id == run.id, ToolCall.status == "pending"))}
    values = {"status": "approved"} if payload.approve else {"status": "denied", "result": "The user denied this action."}
    # Conditional update: a request can be decided exactly once.
    if not db.execute(update(ToolCall).where(ToolCall.id == call_id, ToolCall.status == "pending").values(**values)).rowcount:
        fail(409, "This request was already decided")
    audit(db, auth[0].id, "tool.approved" if payload.approve else "tool.denied", f"{call.tool} call={call_id} chat={call.chat_id}")
    db.commit()
    return {"remaining": db.scalar(select(func.count(ToolCall.id)).where(ToolCall.run_id == call.run_id, ToolCall.status == "pending"))}

@app.post("/api/chats/{chat_id}/workspace-approval/revoke")
async def revoke_workspace_approval(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    c = own_chat(db, chat_id, auth[0].id)
    run = last_run(db, c.id)
    if run and run.status == "running": fail(409, "Stop or wait for the active response before revoking")
    c.workspace_auto_tools = ""
    if run and run.status == "awaiting_approval":
        db.execute(update(ToolCall).where(ToolCall.run_id == run.id, ToolCall.scope_approved == True,
            ToolCall.status == "approved").values(status="pending", scope_approved=False))
    audit(db, auth[0].id, "chat.workspace_revoked", f"chat={c.id}")
    db.commit()
    return {"ok": True}

@app.post("/api/chats/{chat_id}/resume")
async def resume_run(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    c = own_chat(db, chat_id, auth[0].id)
    run = last_run(db, c.id)
    if not run or run.status != "awaiting_approval": fail(409, "Nothing is waiting to resume")
    if db.scalar(select(func.count(ToolCall.id)).where(ToolCall.run_id == run.id, ToolCall.status == "pending")):
        fail(409, "Decide every pending request first")
    if not db.execute(update(Run).where(Run.id == run.id, Run.status == "awaiting_approval").values(status="running")).rowcount:
        fail(409, "Already resumed")
    db.commit()
    return stream(runner.start(run.id, c.id, auth[0].id))

def file_action(action, *args):
    try:
        return action(*args)
    except tools.ToolError as exc:
        fail(422, str(exc))

@app.get("/api/files")
def get_files(auth=Depends(current_auth)):
    return tools.list_files(auth[0].id)

@app.get("/api/files/content")
def get_file(path: str, auth=Depends(current_auth)):
    return PlainTextResponse(file_action(tools.read_file, auth[0].id, path),
        headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

@app.put("/api/files")
def put_file(payload: FilePayload, auth=Depends(current_auth)):
    return {"size": file_action(tools.write_file, auth[0].id, payload.path, payload.content)}

@app.delete("/api/files")
def remove_file(path: str, auth=Depends(current_auth)):
    file_action(tools.delete_file, auth[0].id, path)
    return {"ok": True}

def utc(value):
    return value.isoformat(timespec="seconds") + "Z" if value else None

def schedule_json(db, s):
    jobs = db.scalars(select(ScheduleJob).where(ScheduleJob.schedule_id == s.id).order_by(ScheduleJob.id.desc()).limit(10)).all()
    return {"id": s.id, "name": s.name, "agent_id": s.agent_id, "prompt": s.prompt, "every_minutes": s.every_minutes, "at_time": s.at_time,
            "days": [int(d) for d in s.days], "timezone": s.timezone, "enabled": s.enabled, "next_due_at": utc(s.next_due_at) if s.enabled else None,
            "jobs": [{"id": j.id, "status": j.status, "due_at": utc(j.due_at), "attempts": j.attempts, "error": j.error, "chat_id": j.chat_id,
                      "next_attempt_at": utc(j.next_attempt_at) if j.status == "queued" else None, "finished_at": utc(j.finished_at)} for j in jobs]}

def own_schedule(db, schedule_id, user_id):
    s = db.get(Schedule, schedule_id)
    if not s or s.user_id != user_id: fail(404, "Schedule not found")
    return s

def apply_schedule(db, s, payload):
    agent = db.get(Agent, payload.agent_id)
    if not agent or (not agent.enabled and agent.id != s.agent_id): fail(422, "Choose an active agent")
    values = {**payload.model_dump(), "days": "".join(str(d) for d in sorted(set(payload.days)))}
    timing = ("every_minutes", "at_time", "days", "timezone", "enabled")
    changed = any(getattr(s, k) != values[k] for k in timing)
    for k, v in values.items(): setattr(s, k, v)
    if changed:  # Resuming or retiming starts from now; missed times are not replayed.
        at = now()
        s.next_due_at = at + timedelta(minutes=s.every_minutes) if s.every_minutes else scheduler.next_due(s, at)

@app.get("/api/schedules")
def get_schedules(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return [schedule_json(db, s) for s in db.scalars(select(Schedule).where(Schedule.user_id == auth[0].id).order_by(Schedule.id)).all()]

@app.post("/api/schedules", status_code=201)
def create_schedule(payload: SchedulePayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    if db.scalar(select(func.count(Schedule.id)).where(Schedule.user_id == auth[0].id)) >= MAX_SCHEDULES:
        fail(409, f"You can have up to {MAX_SCHEDULES} schedules")
    s = Schedule(user_id=auth[0].id)
    apply_schedule(db, s, payload)
    db.add(s); db.flush(); audit(db, auth[0].id, "schedule.created", f"schedule={s.id} agent={s.agent_id}"); db.commit()
    return schedule_json(db, s)

@app.put("/api/schedules/{schedule_id}")
def update_schedule(schedule_id: int, payload: SchedulePayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    s = own_schedule(db, schedule_id, auth[0].id)
    apply_schedule(db, s, payload)
    if not s.enabled: scheduler.cancel_queued(db, s.id, "The schedule was paused.")
    audit(db, auth[0].id, "schedule.updated", f"schedule={s.id} enabled={s.enabled}"); db.commit()
    return schedule_json(db, s)

@app.post("/api/schedules/{schedule_id}/run", status_code=202)
def run_schedule(schedule_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    s = own_schedule(db, schedule_id, auth[0].id)
    try:
        db.add(ScheduleJob(schedule_id=s.id, due_at=now()))
        audit(db, auth[0].id, "schedule.run_requested", f"schedule={s.id}"); db.commit()
    except IntegrityError:
        db.rollback()
        fail(409, "This schedule already has a run in progress")
    return schedule_json(db, s)

@app.delete("/api/schedules/{schedule_id}")
async def delete_schedule(schedule_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    s = own_schedule(db, schedule_id, auth[0].id)
    audit(db, auth[0].id, "schedule.deleted", f"schedule={s.id}")
    await scheduler.remove(db, s)
    return {"ok": True}

def connector_json(c, admin):
    return {"id": c.id, "name": c.name, "kind": c.kind, "enabled": c.enabled, **({"config": json.loads(c.config)} if admin else {})}

def apply_connector(c, p):
    saved, old = json.loads(decrypt(c.encrypted_secret or "") or "{}"), json.loads(c.config or "{}")
    if p.kind == "email":
        if not p.host or not connectors.ADDRESS.fullmatch(p.from_addr) or not p.to_addrs or not all(connectors.ADDRESS.fullmatch(a) for a in p.to_addrs):
            fail(422, "Email needs a mail server, a sender and at least one valid recipient")
        if p.username and p.security == "none": fail(422, "Use STARTTLS or TLS when signing in to a mail server")
        config = {k: getattr(p, k) for k in ("host", "port", "security", "username", "from_addr", "to_addrs")}
        # A saved password is only reused with the server and account it was entered for.
        same = all(old.get(k) == config[k] for k in ("host", "port", "security", "username"))
        password = p.password or (saved.get("password", "") if same else "")
        if p.username and not password: fail(422, "Enter the mail server password")
        config["has_password"], secret = bool(password), {"password": password}
    else:
        url = p.url or saved.get("url", "")
        try:
            parsed, host = connectors.parse_url(url)
        except tools.ToolError as exc:
            fail(422, str(exc))
        if p.kind != "webhook" and parsed.scheme != "https": fail(422, "Slack and Discord addresses use https")
        signing = p.signing_secret or (saved.get("signing_secret", "") if url == saved.get("url") else "")
        config, secret = {"host": host, "signed": bool(signing)}, {"url": url, "signing_secret": signing}
    c.name, c.kind, c.enabled, c.config, c.encrypted_secret = p.name, p.kind, p.enabled, json.dumps(config), encrypt(json.dumps(secret))

def save_connector(db, c, actor, action):
    try:
        db.add(c); db.flush()
    except IntegrityError:
        db.rollback()
        fail(409, "A connector with that name already exists")
    audit(db, actor, action, f"connector={c.id} kind={c.kind}"); db.commit()
    return connector_json(c, True)

def find_connector(db, connector_id):
    c = db.get(Connector, connector_id)
    if not c: fail(404, "Connector not found")
    return c

@app.get("/api/connectors")
def get_connectors(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return [connector_json(c, auth[0].role in ("owner", "admin")) for c in db.scalars(select(Connector).order_by(Connector.id))]

@app.post("/api/connectors", status_code=201)
def create_connector(payload: ConnectorPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    c = Connector()
    apply_connector(c, payload)
    return save_connector(db, c, auth[0].id, "connector.created")

@app.put("/api/connectors/{connector_id}")
def update_connector(connector_id: int, payload: ConnectorPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    c = find_connector(db, connector_id)
    if c.kind != payload.kind: fail(422, "Create a new connector to change its type")
    with db.no_autoflush: apply_connector(c, payload)
    return save_connector(db, c, auth[0].id, "connector.updated")

@app.delete("/api/connectors/{connector_id}")
def delete_connector(connector_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    db.delete(find_connector(db, connector_id))
    audit(db, auth[0].id, "connector.deleted", f"connector={connector_id}"); db.commit()
    return {"ok": True}

@app.post("/api/connectors/{connector_id}/test")
async def test_connector(connector_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    c = find_connector(db, connector_id)
    audit(db, auth[0].id, "connector.tested", f"connector={c.id}"); db.commit()
    try:
        await connectors.send(c, "MallardBot test", "This connector works.")
    except tools.ToolError as exc:
        fail(502, str(exc))
    return {"ok": True}

@app.get("/api/notifications")
def get_notifications(auth=Depends(current_auth), db: Session = Depends(db_session)):
    mine = Notification.user_id == auth[0].id
    return {"unread": db.scalar(select(func.count(Notification.id)).where(mine, Notification.read == False)),
            "items": [{"id": n.id, "kind": n.kind, "title": n.title, "chat_id": n.chat_id, "read": n.read, "created_at": utc(n.created_at),
                       "delivery": n.delivery, "delivery_error": n.delivery_error} for n in db.scalars(select(Notification).where(mine).order_by(Notification.id.desc()).limit(50))]}

@app.post("/api/notifications/read")
def read_notifications(payload: ReadPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    query = update(Notification).where(Notification.user_id == auth[0].id)
    db.execute(query.where(Notification.id.in_(payload.ids)).values(read=True) if payload.ids is not None else query.values(read=True))
    db.commit()
    return {"ok": True}

@app.put("/api/profile/notifications")
def set_notify(payload: NotifyPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    db.execute(delete(NotifyPref).where(NotifyPref.user_id == auth[0].id))
    if payload.connector_id is not None:
        c = db.get(Connector, payload.connector_id)
        if not c or not c.enabled: fail(422, "Choose an active connector")
        db.add(NotifyPref(user_id=auth[0].id, connector_id=c.id))
    audit(db, auth[0].id, "profile.notifications", f"connector={payload.connector_id}"); db.commit()
    return payload

@app.get("/api/settings")
def get_settings(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return public_settings(db)

@app.put("/api/settings")
def update_settings(payload: SettingsPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    for k,v in payload.model_dump().items():
        row = db.get(Setting, k)
        if row: row.value = v
        else: db.add(Setting(key=k, value=v))
    audit(db, auth[0].id, "settings.updated")
    db.commit()
    return public_settings(db)

@app.get("/api/users")
def get_users(auth=Depends(auth_admin), db: Session = Depends(db_session)):
    return [user_json(u) for u in db.scalars(select(User).order_by(User.id)).all()]

@app.post("/api/users", status_code=201)
def add_user(payload: UserPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    if db.scalar(select(User).where(User.username == payload.username)):
        fail(409, "Username already exists")
    u = User(username=payload.username, password_hash=hash_password(payload.password), role=payload.role)
    db.add(u); db.flush(); audit(db, auth[0].id, "user.created", str(u.id)); db.commit()
    return user_json(u)

@app.put("/api/users/{user_id}")
def update_user(user_id: int, payload: UserUpdate, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    u = db.get(User, user_id)
    if not u: fail(404, "User not found")
    if u.role == "owner": fail(403, "Owner account cannot be disabled or reassigned")
    if u.id == auth[0].id and (not payload.enabled or payload.role != "admin"):
        fail(409, "Cannot remove your own administrator access")
    u.role = payload.role; u.enabled = payload.enabled
    if not u.enabled:
        db.execute(delete(LoginSession).where(LoginSession.user_id == u.id))
    audit(db, auth[0].id, "user.updated", str(u.id)); db.commit()
    return user_json(u)

@app.get("/api/audit")
def get_audit(auth=Depends(auth_admin), db: Session = Depends(db_session)):
    return [{"action": r.action, "actor_id": r.actor_id, "details": r.details, "created_at": r.created_at.isoformat()} for r in db.scalars(select(Audit).order_by(Audit.id.desc()).limit(100)).all()]

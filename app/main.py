"""MallardBot: model-independent, self-hosted multi-agent assistant."""
import ipaddress
import asyncio
import difflib
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, func, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from .db import DATA_DIR, SessionLocal, engine, LOCK_BOOTSTRAP, exclusive, migrate, User, LoginSession, Provider, Agent, AgentMemory, Chat, Message, Setting, Audit, AgentTool, Run, ToolCall, Schedule, ScheduleJob, AgentHandoff, AgentMcpTool, Connector, McpServer, McpAccount, GitAccount, Trigger, Bot, BotLink, InboundEvent, Notification, NotifyPref, RepoRule, WorkItem, WorkNote, WorkShare, CommandRun, now
from . import backup, bots, commands, connectors, github, inbound, mcp, notify, oauth, providers, rules, runner, scheduler, tools, work
from .proxy import EdgeConfig, EdgeMiddleware
from .security import decrypt, encrypt, hash_password, valid_password, new_session, token_hash

MAX_SCHEDULES = MAX_TRIGGERS = 20
EDGE = EdgeConfig.from_env()  # Invalid proxy settings stop startup.

class HideSecrets(logging.Filter):
    """Webhook addresses and sign-in codes are credentials, so the access log leaves them out."""
    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(re.sub(r"(/hooks/|/oauth/mcp/callback\?).*", r"\1[hidden]", a) if isinstance(a, str) else a for a in record.args)
        return True
logging.getLogger("uvicorn.access").addFilter(HideSecrets())

class Gate:
    """Counts requests that use the database, and turns new ones away while a restore replaces it."""
    def __init__(self):
        self.lock, self.active, self.closed = threading.Lock(), 0, False
    def enter(self):
        with self.lock:
            if self.closed: return False
            self.active += 1
            return True
    def leave(self):
        with self.lock: self.active -= 1
GATE = Gate()
BACKGROUND = []

def start_background():
    BACKGROUND[:] = [asyncio.create_task(job()) for job in (scheduler.loop, scheduler.deliver_loop, inbound.loop, inbound.reply_loop, bots.loop)]

async def stop_background():
    for task in BACKGROUND: task.cancel()
    if BACKGROUND: await asyncio.wait(BACKGROUND)
    BACKGROUND.clear()

@asynccontextmanager
async def lifespan(_):
    backup.clean_up()
    migrate()
    runner.recover()
    start_background()
    yield
    await stop_background()
    await runner.shutdown()

app = FastAPI(title="MallardBot", version="0.8.0", lifespan=lifespan, docs_url=None, redoc_url=None)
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

class McpGrant(BaseModel):
    """fingerprint is the definition the administrator reviewed, as listed by /api/mcp-servers."""
    server_id: int
    tool: str = Field(max_length=128)
    fingerprint: str = Field(max_length=64)

class McpPayload(BaseModel):
    """Leave url or token empty when updating to keep the saved value."""
    name: str = Field(min_length=2, max_length=80)
    url: str = Field(default="", max_length=2000)
    token: str = Field(default="", max_length=5000, pattern=r"^([\x21-\x7e]([\x20-\x7e]*[\x21-\x7e])?)?$")
    header: str = Field(default="Authorization", max_length=64)
    auth: str = Field(default="token", pattern=r"^(token|oauth)$")  # oauth: each person signs in with their own account
    client_id: str = Field(default="", max_length=2000, pattern=r"^[\x20-\x7e]*$")  # Only when the sign-in server has no automatic registration
    client_secret: str = Field(default="", max_length=5000, pattern=r"^[\x20-\x7e]*$")
    clear_token: bool = False
    enabled: bool = True

class SignInAnswer(BaseModel):
    state: str = Field(max_length=200)
    code: str = Field(default="", max_length=10000)
    iss: str = Field(default="", max_length=2000)
    error: str = Field(default="", max_length=200)

class GitHubPayload(BaseModel):
    token: str = Field(min_length=1, max_length=300)

class TriggerPayload(BaseModel):
    """Leave signing_secret empty when updating to keep the saved one."""
    name: str = Field(min_length=2, max_length=80)
    agent_id: int
    prompt: str = Field(min_length=1, max_length=20000)
    signing_secret: str = Field(default="", max_length=500)
    clear_signing: bool = False
    enabled: bool = True

class BotPayload(BaseModel):
    """Leave token empty when updating to keep the saved one."""
    name: str = Field(min_length=2, max_length=80)
    kind: str = Field(pattern=r"^(telegram|discord)$")
    agent_id: int
    token: str = Field(default="", max_length=300)
    enabled: bool = True

class CheckPayload(BaseModel):
    model: str = Field(default="", max_length=200)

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
    mcp_tools: list[McpGrant] | None = Field(default=None, max_length=60)  # None leaves them unchanged

class DecisionPayload(BaseModel):
    approve: bool
    allow_workspace: bool = False

class FilePayload(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=tools.MAX_FILE_BYTES)

class MessagePayload(BaseModel):
    content: str = Field(min_length=1, max_length=20000)

class MemoryPayload(BaseModel):
    content: str = Field(max_length=runner.MAX_MEMORY_CHARS)
    previous: str | None = None  # What the editor was showing; a mismatch means memory changed meanwhile.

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

class RulesPayload(BaseModel):
    """Only the actions named are changed."""
    rules: dict[str, str] = Field(max_length=len(rules.CHOICES))

    @model_validator(mode="after")
    def check_rules(self):
        if any(value not in rules.CHOICES.get(action, ()) for action, value in self.rules.items()): raise ValueError("Unknown repository rule")
        return self

class WorkPayload(BaseModel):
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")
    details: str = Field(default="", max_length=8000)
    status: str = Field(default="open", pattern=f"^({'|'.join(work.STATUSES)})$")
    agent_id: int | None = None
    version: int | None = None  # Required when updating: the version the editor was showing.

class NotePayload(BaseModel):
    content: str = Field(min_length=1, max_length=4000, pattern=r"\S")

class SharePayload(BaseModel):
    user_id: int
    role: str = Field(pattern=f"^({'|'.join(work.ROLES)})$")

class CommandsPayload(BaseModel):
    enabled: bool
    allowed: list[str] = Field(max_length=200)
    timeout: int = Field(ge=commands.TIMEOUTS[0], le=commands.TIMEOUTS[1])

class BackupPayload(BaseModel):
    """name picks a copy saved before a restore; empty makes a new backup."""
    password: str = Field(max_length=200)
    name: str = Field(default="", max_length=80)

class RestorePayload(BaseModel):
    """The password is that of the signed-in owner, and is only needed when this installation is in use."""
    upload: str = Field(max_length=100)
    password: str = Field(default="", max_length=200)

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
    if not GATE.enter(): fail(503, "A backup is being restored. Try again in a minute.")
    try:
        with SessionLocal() as db:
            yield db
    finally: GATE.leave()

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

def mcp_grants(db):
    """Every grant by agent. active is false when the tool changed or its server is off or gone."""
    result, current = defaultdict(list), {}
    for s in db.scalars(select(McpServer).where(McpServer.enabled == True)):
        for t in mcp.catalog(s).values(): current[s.id, t["name"]] = mcp.fingerprint(s, t)
    for g in db.scalars(select(AgentMcpTool).order_by(AgentMcpTool.server_id, AgentMcpTool.tool)):
        result[g.agent_id].append({"server_id": g.server_id, "tool": g.tool, "fingerprint": g.fingerprint, "active": current.get((g.server_id, g.tool)) == g.fingerprint})
    return result

def agent_json(a, granted=(), handoffs=(), mcp_tools=()):
    return {"mcp_tools": list(mcp_tools), "id": a.id, "avatar": a.avatar, "tools": list(granted), "handoffs": list(handoffs), "name": a.name, "description": a.description, "instructions": a.instructions, "model": a.model, "provider_id": a.provider_id, "temperature": a.temperature, "enabled": a.enabled}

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
    # Scheduled and webhook conversations are listed with their schedule or trigger instead.
    scheduled = select(ScheduleJob.chat_id).where(ScheduleJob.chat_id.is_not(None)).union(select(InboundEvent.chat_id).where(InboundEvent.chat_id.is_not(None), InboundEvent.trigger_id.is_not(None)))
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
            granted, targets, connected = grants(db), handoff_ids(db), mcp_grants(db)
            base["memory_agent_ids"] = db.scalars(select(AgentMemory.agent_id).where(AgentMemory.user_id == user.id)).all()
            pref = db.get(NotifyPref, user.id)
            base["notify_connector_id"] = pref.connector_id if pref else None
            base["agents"] = [agent_json(a, granted[a.id], targets[a.id], connected[a.id]) for a in db.scalars(select(Agent).where(Agent.enabled == True).order_by(Agent.id)).all()]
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
    base_url, headers = p.base_url, providers.auth_headers(p)
    db.rollback()
    try:
        found, note = await providers.list_models(base_url, headers)
    except providers.ProviderError as exc:
        fail(502, str(exc))
    return {"models": found, **({"note": note} if note else {})}

@app.post("/api/providers/{provider_id}/check")
async def check_provider(provider_id: int, payload: CheckPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    """Send up to four small requests, as an agent would. A paid provider may charge for them."""
    p = db.get(Provider, provider_id)
    if not p or not p.enabled: fail(404, "Provider unavailable")
    model = payload.model.strip() or db.scalar(select(Agent.model).where(Agent.provider_id == p.id).order_by(Agent.enabled.desc(), Agent.id).limit(1)) or ""
    base_url, headers = p.base_url, providers.auth_headers(p)
    audit(db, auth[0].id, "provider.checked", f"provider={p.id} model={model}"); db.commit()
    return {"model": model, "steps": await providers.check(base_url, headers, model)}

@app.get("/api/agents")
def get_agents(auth=Depends(current_auth), db: Session = Depends(db_session)):
    granted, targets, connected = grants(db), handoff_ids(db), mcp_grants(db)
    return [agent_json(a, granted[a.id], targets[a.id], connected[a.id]) for a in db.scalars(select(Agent).order_by(Agent.id)).all()]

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
    if payload.previous is not None and payload.previous != (row.content if row else ""):
        fail(409, "This memory changed while you were editing. Copy your text, reopen it and try again.")
    content = payload.content.strip()
    if content:
        if row: row.content = content
        else: db.add(AgentMemory(user_id=key[0], agent_id=key[1], content=content))
    elif row: db.delete(row)
    audit(db, key[0], "memory.updated" if content else "memory.cleared", f"agent={agent_id}")
    db.commit()
    return {"content": content}

@app.delete("/api/agents/{agent_id}/memory")
def delete_memory(agent_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    exclusive(db, LOCK_BOOTSTRAP)
    row = db.get(AgentMemory, (auth[0].id, agent_id))
    if not row: fail(404, "Nothing is saved for this agent")
    db.delete(row); audit(db, auth[0].id, "memory.deleted", f"agent={agent_id}"); db.commit()
    return {"ok": True}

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

def set_mcp_tools(db, actor, agent_id, wanted):
    if wanted is not None:
        servers, chosen = {}, {}
        for g in wanted:
            server = servers.setdefault(g.server_id, db.get(McpServer, g.server_id))
            tool = mcp.catalog(server).get(g.tool) if server else None
            if not tool: fail(422, f"The MCP tool {g.tool} is no longer offered")
            if mcp.fingerprint(server, tool) != g.fingerprint: fail(409, f"The MCP tool {g.tool} changed. Review it, then select it again.")
            chosen[g.server_id, g.tool] = g.fingerprint
        db.execute(delete(AgentMcpTool).where(AgentMcpTool.agent_id == agent_id))
        for (server_id, name), fingerprint in chosen.items():
            db.add(AgentMcpTool(agent_id=agent_id, server_id=server_id, tool=name, fingerprint=fingerprint))
        audit(db, actor, "agent.mcp_tools.set", f"agent={agent_id} tools={','.join(f'{s}:{n}' for s, n in sorted(chosen)) or 'none'}")
    db.flush()
    return mcp_grants(db)[agent_id]

@app.post("/api/agents", status_code=201)
def create_agent(payload: AgentPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    if not db.get(Provider, payload.provider_id): fail(422, "Provider not found")
    a = Agent(**payload.model_dump(exclude={"tools", "handoffs", "mcp_tools"}, exclude_none=True))
    db.add(a); db.flush(); granted = set_grants(db, auth[0].id, a.id, payload.tools); targets = set_handoffs(db, auth[0].id, a.id, payload.handoffs)
    connected = set_mcp_tools(db, auth[0].id, a.id, payload.mcp_tools)
    audit(db, auth[0].id, "agent.created", str(a.id)); db.commit()
    return agent_json(a, granted, targets, connected)

@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: int, payload: AgentPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    a = db.get(Agent, agent_id)
    if not a: fail(404, "Agent not found")
    if not db.get(Provider, payload.provider_id): fail(422, "Provider not found")
    for k,v in payload.model_dump(exclude={"tools", "handoffs", "mcp_tools"}, exclude_none=True).items(): setattr(a,k,v)
    db.execute(update(Chat).where(Chat.agent_id == a.id).values(workspace_auto_tools=""))  # Agent/model changes require fresh consent.
    granted = set_grants(db, auth[0].id, a.id, payload.tools); targets = set_handoffs(db, auth[0].id, a.id, payload.handoffs)
    connected = set_mcp_tools(db, auth[0].id, a.id, payload.mcp_tools)
    audit(db, auth[0].id, "agent.updated", str(a.id)); db.commit()
    return agent_json(a, granted, targets, connected)

@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    a = db.get(Agent, agent_id)
    if not a: fail(404, "Agent not found")
    if db.scalar(select(func.count(Chat.id)).where(Chat.agent_id == a.id)):
        fail(409, "Agent has conversations. Disable it instead to preserve history.")
    if db.scalar(select(func.count(Schedule.id)).where(Schedule.agent_id == a.id)):
        fail(409, "Agent is used by a schedule. Disable it instead.")
    if db.scalar(select(func.count(Trigger.id)).where(Trigger.agent_id == a.id)) or db.scalar(select(func.count(Bot.id)).where(Bot.agent_id == a.id)):
        fail(409, "Agent is used by a webhook trigger or a chat bot. Disable it instead.")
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

def call_json(t, user_id, git_login="", always=()):
    """always holds the repositories whose files may only be changed one approval at a time."""
    arguments = json.loads(t.arguments)
    asks = ("write_file",) if rules.repo_of(str(arguments.get("path", ""))) in always else ()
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
        note = "Downloads a repository into your private workspace. No code is run." + (f" If it is private, your GitHub account {git_login} is used." if git_login else "")
        try:
            canonical, destination = tools.repo_location(arguments["url"])
            note += f" Source: {canonical}. Destination: {destination}. Shallow default-branch clone, no submodules; existing folders are never overwritten."
        except (tools.ToolError, KeyError, TypeError):
            note += " Invalid or unsupported repository URL."
    if t.tool == "git_switch": note = "Changes which branch is checked out in this local clone, downloading it from GitHub if needed. Git stops if local changes would be lost. GitHub itself is not changed."
    if t.tool == "git_commit": note = "Commits exactly the changes below to the branch shown, in your workspace only. GitHub is not changed."
    if t.tool == "git_push": note = "Sends exactly the commits below to GitHub, where people with access to the repository can see them. Never overwrites work that is already there."
    if t.tool == "git_open_pr": note = f"Opens a pull request on GitHub as {git_login or 'you'}. Nothing is merged, but it can start automated checks and notify people."
    if t.tool == "git_remove": note = "Permanently deletes this local clone and any local changes. The remote repository is unchanged."
    if t.tool == "fetch_url": note = "Makes an external web request to the exact URL shown. Review the URL for sensitive information."
    if t.tool == "send_message": note = "Sends the exact subject and message below to the configured external destination. This cannot be undone."
    if t.tool == "read_file": note = "Reads a text file from your private workspace; does not modify it."
    if t.tool == "list_files": note = "Lists files in your private workspace; does not modify them."
    if t.tool == "remember": note = "Adds this line to your private memory for this agent, which is sent to its model in future chats. You can edit or delete it under Agents, Memory."
    if t.tool == "run_command": note = "Runs this one command in the isolated command runner: no network, no access to your other files, accounts or keys. It can still run any code those files contain. The output goes to the agent's model."
    if t.tool == "work_update" and t.preview: note = "Changes a work item that other people can see. Your approval covers this one change."
    if t.label: note = "Runs on the external MCP server named above, which receives exactly these arguments. MallardBot cannot undo what happens there. Your approval covers this one call."
    return {"id": t.id, "label": t.label, "tool": t.tool, "arguments": arguments, "status": t.status, "result": t.result,
            "note": note, "preview": t.preview or preview, "scope_approved": t.scope_approved,
            "can_allow_workspace": t.tool in tools.WORKSPACE_AUTO_TOOLS and t.tool not in asks}

@app.get("/api/chats/{chat_id}")
def read_chat(chat_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    c = own_chat(db, chat_id, auth[0].id)
    messages = db.scalars(select(Message).where(Message.chat_id == c.id).order_by(Message.id)).all()
    calls, git = defaultdict(list), db.get(GitAccount, auth[0].id)
    always = set(db.scalars(select(RepoRule.repo).where(RepoRule.user_id == auth[0].id, RepoRule.action == "write", RepoRule.rule.in_(("always", "block")))))
    run = last_run(db, c.id)
    progress = dict(runner.progress(run.id)) if run else {}
    for t in db.scalars(select(ToolCall).where(ToolCall.chat_id == c.id).order_by(ToolCall.id)):
        calls[t.message_id].append({**call_json(t, auth[0].id, git.login if git else "", always), "progress": progress.get(t.id, "") if t.status == "executing" else ""})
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

@app.post("/api/tool-calls/{call_id}/stop")
async def stop_tool_call(call_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    """Stop one command. The agent is told, and carries on."""
    call = db.get(ToolCall, call_id)
    if not call: fail(404, "Tool request not found")
    own_chat(db, call.chat_id, auth[0].id)
    if call.tool != "run_command" or not runner.stop_call(call.run_id, call_id): fail(409, "This command is not running")
    audit(db, auth[0].id, "command.stopped", f"call={call_id} chat={call.chat_id}"); db.commit()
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
        before, c.workspace_auto_tools = c.workspace_auto_tools, ",".join(sorted(allowed))
        def covered(item): return rules.decide(db, c, item.tool, json.loads(item.arguments)) == "auto"
        if not covered(call):
            c.workspace_auto_tools = before
            fail(422, "Your rules for this repository ask every time. Choose Allow once.")
        # Approve all eligible pending requests from this run, not other action types.
        pending = db.scalars(select(ToolCall).where(ToolCall.run_id == run.id, ToolCall.status == "pending", ToolCall.tool.in_(allowed))).all()
        for item in filter(covered, pending):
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

# --- Repositories and their rules --------------------------------------------

def cloned(user_id):
    root = tools.workspace(user_id) / "repositories"
    return sorted(f"{p.parent.parent.name}/{p.parent.name}".lower() for p in root.glob("*/*/.git") if p.is_dir()) if root.is_dir() else []

@app.get("/api/repositories")
def get_repositories(auth=Depends(current_auth), db: Session = Depends(db_session)):
    """Cloned repositories, and removed ones that still have rules."""
    here = cloned(auth[0].id)
    ruled = db.scalars(select(RepoRule.repo).where(RepoRule.user_id == auth[0].id)).all()
    return [{"repo": r, "cloned": r in here, "rules": rules.rules(db, auth[0].id, r)} for r in sorted({*here, *ruled})]

@app.put("/api/repositories/{owner}/{name}/rules")
def set_repository_rules(owner: str, name: str, payload: RulesPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    user_id, repo = auth[0].id, f"{owner}/{name}".lower()
    exclusive(db, LOCK_BOOTSTRAP)
    if repo not in cloned(user_id) and not db.scalar(select(RepoRule.repo).where(RepoRule.user_id == user_id, RepoRule.repo == repo).limit(1)): fail(404, "Repository not found")
    for action, rule in payload.rules.items():
        db.execute(delete(RepoRule).where(RepoRule.user_id == user_id, RepoRule.repo == repo, RepoRule.action == action))
        if rule != "ask": db.add(RepoRule(user_id=user_id, repo=repo, action=action, rule=rule))
    audit(db, user_id, "repository.rules", f"repo={repo} " + " ".join(f"{a}={r}" for a, r in sorted(payload.rules.items()))); db.commit()
    return {"repo": repo, "cloned": repo in cloned(user_id), "rules": rules.rules(db, user_id, repo)}

# --- Work items ---------------------------------------------------------------

def work_json(db, item, user_id):
    owner = item.user_id == user_id
    return {"id": item.id, "title": item.title, "details": item.details, "status": item.status, "agent_id": item.agent_id, "version": item.version, "updated_at": utc(item.updated_at),
        "role": work.access(db, user_id, item.id)[1], "owner": work.username(db, item.user_id), "shared": bool(not owner or work.shares(db, item))}

def work_detail(db, item, user):
    """Conversation links are for the person whose conversation it is; notes show everyone who wrote them."""
    found, owner = work.notes(db, item, work.MAX_NOTES), work.username(db, item.user_id)
    mine = set(db.scalars(select(Chat.id).where(Chat.user_id == user.id, Chat.id.in_([n.chat_id for n in found if n.chat_id]))))
    return {**work_json(db, item, user.id), "shares": [{"user_id": i, "username": n, "role": r} for i, n, r in work.shares(db, item)],
        "notes": [{"id": n.id, "content": n.content, "agent_name": n.agent_name, "author": n.author or owner, "chat_id": n.chat_id if n.chat_id in mine else None, "created_at": utc(n.created_at)} for n in found]}

def find_work(db, item_id, user_id, need="view"):
    """need: view, edit or owner."""
    try: item, role = work.access(db, user_id, item_id)
    except tools.ToolError: fail(404, "Work item not found")
    if need == "edit" and role == "view": fail(403, "This item was shared with you for viewing only")
    if need == "owner" and role != "owner": fail(403, "Only the person who owns this item can do that")
    return item

@app.get("/api/work")
def get_work(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return [work_json(db, i, auth[0].id) for i in work.ordered(db, auth[0].id)]

@app.get("/api/work/{item_id}")
def read_work(item_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    return work_detail(db, find_work(db, item_id, auth[0].id), auth[0])

@app.post("/api/work", status_code=201)
def create_work(payload: WorkPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    exclusive(db, LOCK_BOOTSTRAP)
    if payload.agent_id and not db.get(Agent, payload.agent_id): fail(422, "Unknown agent")
    try: item = work.create(db, auth[0].id, payload.title, payload.details, payload.agent_id)
    except tools.ToolError as exc: fail(409, str(exc))
    item.status = payload.status
    audit(db, auth[0].id, "work.added", f"item={item.id}"); db.commit()
    return work_detail(db, item, auth[0])

@app.put("/api/work/{item_id}")
def update_work(item_id: int, payload: WorkPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    exclusive(db, LOCK_BOOTSTRAP)
    item = find_work(db, item_id, auth[0].id, "edit")
    if payload.version != item.version: fail(409, "This item changed while you were editing. Copy your text, reopen it and try again.")
    if payload.agent_id and not db.get(Agent, payload.agent_id): fail(422, "Unknown agent")
    work.change(item, title=payload.title.strip(), details=payload.details.strip(), status=payload.status, agent_id=payload.agent_id)
    audit(db, auth[0].id, "work.updated", f"item={item.id} status={item.status}"); db.commit()
    return work_detail(db, item, auth[0])

@app.post("/api/work/{item_id}/notes", status_code=201)
def note_work(item_id: int, payload: NotePayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    exclusive(db, LOCK_BOOTSTRAP)
    item = find_work(db, item_id, auth[0].id, "edit")
    try: work.add_note(db, item, payload.content.strip(), author=auth[0].username)
    except tools.ToolError as exc: fail(409, str(exc))
    item.updated_at = now(); db.commit()
    return work_detail(db, item, auth[0])

@app.delete("/api/work/{item_id}")
def delete_work(item_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    db.delete(find_work(db, item_id, auth[0].id, "owner"))
    audit(db, auth[0].id, "work.deleted", f"item={item_id}"); db.commit()
    return {"ok": True}

@app.get("/api/people")
def get_people(auth=Depends(current_auth), db: Session = Depends(db_session)):
    """Names to share with. Any member can see who else has an active account, and nothing more."""
    return [{"id": i, "username": n} for i, n in db.execute(select(User.id, User.username).where(User.enabled == True, User.id != auth[0].id).order_by(User.username))]

@app.put("/api/work/{item_id}/shares")
def share_work(item_id: int, payload: SharePayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    exclusive(db, LOCK_BOOTSTRAP)
    item, person = find_work(db, item_id, auth[0].id, "owner"), db.get(User, payload.user_id)
    if not person or not person.enabled or person.id == auth[0].id: fail(422, "Choose someone with an active account")
    share = db.get(WorkShare, (item.id, person.id))
    if share: share.role = payload.role
    else:
        db.add(WorkShare(item_id=item.id, user_id=person.id, role=payload.role))
        notify.add(db, person.id, "work", f"{auth[0].username} shared work item #{item.id} with you")
    work.change(item)  # A pending agent change was approved for a different audience.
    audit(db, auth[0].id, "work.shared", f"item={item.id} user={person.id} role={payload.role}"); db.commit()
    return work_detail(db, item, auth[0])

@app.delete("/api/work/{item_id}/shares/{user_id}")
def unshare_work(item_id: int, user_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    """The owner can remove anyone. Others can remove themselves."""
    exclusive(db, LOCK_BOOTSTRAP)
    item = find_work(db, item_id, auth[0].id, "view" if user_id == auth[0].id else "owner")
    if not db.execute(delete(WorkShare).where(WorkShare.item_id == item.id, WorkShare.user_id == user_id)).rowcount: fail(404, "This item is not shared with that person")
    work.change(item)
    audit(db, auth[0].id, "work.unshared", f"item={item.id} user={user_id}"); db.commit()
    return {"ok": True}

# --- Commands -----------------------------------------------------------------

@app.get("/api/commands")
async def get_commands(auth=Depends(auth_admin), db: Session = Depends(db_session)):
    cfg = commands.config(db)
    names = dict(db.execute(select(User.id, User.username)).all())
    runs = db.scalars(select(CommandRun).order_by(CommandRun.id.desc()).limit(50)).all()
    return {"enabled": cfg.enabled, "allowed": cfg.allowed, "timeout": cfg.timeout, "available": await commands.available(),
        "runs": [{"id": r.id, "username": names.get(r.user_id, ""), "agent_name": r.agent_name, "command": r.command, "path": r.path, "status": r.status, "exit_code": r.exit_code, "seconds": r.seconds, "created_at": utc(r.created_at)} for r in runs]}

@app.put("/api/commands")
def set_commands(payload: CommandsPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    try: allowed = commands.clean_allowed(payload.allowed)
    except tools.ToolError as exc: fail(422, str(exc))
    if payload.enabled and not allowed: fail(422, "List at least one command before turning this on")
    commands.save(db, payload.enabled, allowed, payload.timeout)
    audit(db, auth[0].id, "commands.settings", f"enabled={payload.enabled} timeout={payload.timeout} allowed={'; '.join(allowed)}"); db.commit()
    return {"enabled": payload.enabled, "allowed": allowed, "timeout": payload.timeout}

# --- Backup and restore ------------------------------------------------------

MAX_UPLOAD = 2_000_000_000
UPLOAD_SECONDS = 1800
UPLOADS: dict[str, tuple] = {}  # One checked backup at a time: {id: (file, user id or None, expires)}
BACKUP_BUSY, UPLOAD_LOCK = threading.Lock(), asyncio.Lock()

def confirm_password(user, password):
    """Sensitive owner actions ask again, with the same limit as signing in."""
    bucket, cutoff = ATTEMPTS[f"user:{user.id}"], time.monotonic() - 300
    while bucket and bucket[0] < cutoff: bucket.popleft()
    if len(bucket) >= 10: fail(429, "Too many attempts. Try again in five minutes.")
    if not valid_password(password, user.password_hash):
        bucket.append(time.monotonic())
        fail(403, "That password is not correct")
    bucket.clear()

def restore_user(request: Request, db: Session = Depends(db_session)):
    """The signed-in owner. None on an installation nobody has claimed, which anyone who can reach it could claim anyway."""
    if db.scalar(select(func.count(User.id))) == 0: return None
    return owner_only(current_auth(request, db))[0]

@app.get("/api/backups")
def get_backups(auth=Depends(owner_only)):
    return [{"name": p.name, "size": p.stat().st_size} for p in backup.saved_copies()]

@app.post("/api/backup")
def download_backup(payload: BackupPayload, auth=Depends(owner_only), db: Session = Depends(db_session)):
    """The whole installation, including the encryption key, as the command line makes it."""
    confirm_password(auth[0], payload.password)
    headers = {"Cache-Control": "no-store"}
    if payload.name:
        path = next((p for p in backup.saved_copies() if p.name == payload.name), None)
        if not path: fail(404, "That copy no longer exists")
        audit(db, auth[0].id, "backup.downloaded", path.name); db.commit()
        return FileResponse(path, media_type="application/gzip", filename=path.name, headers=headers)
    if not BACKUP_BUSY.acquire(blocking=False): fail(409, "Another backup is being made. Try again shortly.")
    path = DATA_DIR / f".backup-{secrets.token_hex(8)}"
    try:
        audit(db, auth[0].id, "backup.downloaded"); db.commit()
        backup.create_file(path)
        made = open(path, "rb")
    except (backup.BackupError, OSError) as exc:
        fail(500, str(exc) if isinstance(exc, backup.BackupError) else "The backup could not be written. Check the free space on the server.")
    finally:
        path.unlink(missing_ok=True)  # The open file stays readable, and nothing is left behind if the download is cut off.
        BACKUP_BUSY.release()
    def chunks():
        with made:
            while chunk := made.read(1 << 18): yield chunk
    return StreamingResponse(chunks(), media_type="application/gzip", headers={**headers, "Content-Length": str(os.fstat(made.fileno()).st_size),
        "Content-Disposition": f'attachment; filename="mallardbot-backup-{backup.stamp()}.tar.gz"'})

def drop_uploads():
    for path, _, _ in UPLOADS.values(): path.unlink(missing_ok=True)
    UPLOADS.clear()

@app.post("/api/restore/check")
async def check_restore(request: Request, user=Depends(restore_user), db: Session = Depends(db_session)):
    """Receive a backup file as the request body and check all of it. Nothing is replaced yet."""
    # This type makes browsers refuse the request from other sites, also before there is a session to protect.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/gzip": fail(415, "Send the backup file as application/gzip")
    user_id = user.id if user else None
    db.rollback()
    if UPLOAD_LOCK.locked(): fail(409, "Another backup is being checked. Try again shortly.")
    async with UPLOAD_LOCK:
        drop_uploads()
        name = secrets.token_urlsafe(24)
        path, size = DATA_DIR / f".upload-{secrets.token_hex(8)}", 0
        try:
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD: fail(413, "This file is too large. Use the restore command on the server.")
                    if backup.shutil.disk_usage(DATA_DIR).free < backup.MIN_FREE: fail(507, "There is not enough free disk space on the server.")
                    out.write(chunk)
            manifest = await asyncio.to_thread(backup.check_file, path)
        except BaseException as exc:
            path.unlink(missing_ok=True)
            if isinstance(exc, (backup.BackupError, OSError)): fail(422, str(exc) if isinstance(exc, backup.BackupError) else "The file could not be read")
            raise
        UPLOADS[name] = (path, user_id, time.monotonic() + UPLOAD_SECONDS)
    return {"upload": name, "created_at": manifest["created_at"], "accounts": manifest["rows"].get("users", 0), "conversations": manifest["rows"].get("chats", 0),
            "files": sum(n.startswith("workspaces/") for n in manifest["files"])}

@app.post("/api/restore")
async def restore_backup(payload: RestorePayload, user=Depends(restore_user), db: Session = Depends(db_session)):
    """Replace everything with a checked backup. Everyone is signed out, and a copy of the present state is saved first."""
    user_id = user.id if user else None
    if user: confirm_password(user, payload.password)
    path, owner, expires = UPLOADS.get(payload.upload, (None, None, 0))
    if not path or owner != user_id or expires < time.monotonic(): fail(404, "Choose the backup file again")
    if GATE.closed: fail(409, "A backup is already being restored")
    db.close()
    GATE.closed, saved = True, ""
    try:
        await stop_background()
        await runner.shutdown()
        for _ in range(150):  # Let other requests finish. One of the active ones is this.
            if GATE.active <= 1: break
            await asyncio.sleep(.1)
        else: fail(409, "The server is busy. Nothing was changed. Try again in a minute.")
        with open(path, "rb") as source:
            if user_id: saved = await asyncio.to_thread(backup.save_copy)
            await asyncio.to_thread(backup.restore, source, bool(user_id))
        engine.dispose()
        for memory in (bots.CODES, bots.STRANGERS, oauth.PENDING, ATTEMPTS): memory.clear()
        runner.recover()
        with SessionLocal() as fresh:
            audit(fresh, None, "backup.restored", f"previous={saved}"); fresh.commit()
        drop_uploads()
    except (backup.BackupError, RuntimeError, OSError) as exc:
        print(f"restore failed: {type(exc).__name__}", flush=True)
        fail(422, f"Nothing was changed. {exc}" if isinstance(exc, (backup.BackupError, RuntimeError)) else "Nothing was changed. The server could not write the files.")
    finally:
        GATE.closed = False
        start_background()
    return {"ok": True, "saved": saved}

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

def mcp_json(s):
    return {"id": s.id, "name": s.name, "enabled": s.enabled, "auth": "token", "client_id": "", **json.loads(s.config), "protocol": s.protocol, "error": s.error, "checked_at": utc(s.checked_at),
            "skipped": json.loads(s.skipped), "tools": [{"name": t["name"], "description": t["description"], "schema": t["schema"], "fingerprint": mcp.fingerprint(s, t)} for t in mcp.catalog(s).values()]}

def apply_mcp(s, p):
    if not mcp.allowed_header(p.header): fail(422, "That header name cannot be used for a token")
    saved = json.loads(decrypt(s.encrypted_secret or "") or "{}")
    url = p.url.strip() or saved.get("url", "")
    try:
        parsed, host = connectors.parse_url(url)
    except tools.ToolError as exc:
        fail(422, str(exc))
    if parsed.fragment: fail(422, "Remove the # part of the URL")
    old = json.loads(s.config or "{}")
    # Switching between a shared token and personal sign-in changes whose access a tool has, so grants need another look.
    moved = url != saved.get("url") or p.auth != old.get("auth", "token")
    # A saved token is never sent to an address it was not entered for.
    token = "" if p.auth == "oauth" else p.token or ("" if moved or p.clear_token else saved.get("token", ""))
    client = {}
    if p.auth == "oauth":
        known = {} if moved else saved.get("oauth", {})
        client = {"client_id": p.client_id.strip(), "client_secret": p.client_secret or (known.get("client_secret", "") if known.get("client_id") == p.client_id.strip() else "")}
        if client["client_id"] == known.get("client_id", ""): client["clients"] = known.get("clients", {})
    if moved: s.identity, s.tools, s.skipped, s.protocol, s.error, s.checked_at = secrets.token_hex(16), "[]", "[]", "", "", None
    s.name, s.enabled, s.config = p.name, p.enabled, json.dumps({"host": host, "header": p.header, "has_token": bool(token), "auth": p.auth,
        "client_id": client.get("client_id", ""), "has_client_secret": bool(client.get("client_secret"))})
    s.encrypted_secret = encrypt(json.dumps({"url": url, "token": token, "oauth": client}))

def save_mcp(db, s, actor, action):
    try:
        db.add(s); db.flush()
    except IntegrityError:
        db.rollback()
        fail(409, "An MCP server with that name already exists")
    audit(db, actor, action, f"mcp={s.id} enabled={s.enabled}"); db.commit()
    return mcp_json(s)

def find_mcp(db, server_id):
    s = db.get(McpServer, server_id)
    if not s: fail(404, "MCP server not found")
    return s

@app.get("/api/mcp-servers")
def get_mcp_servers(auth=Depends(auth_admin), db: Session = Depends(db_session)):
    return [mcp_json(s) for s in db.scalars(select(McpServer).order_by(McpServer.id))]

@app.post("/api/mcp-servers", status_code=201)
def create_mcp_server(payload: McpPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    s = McpServer()
    apply_mcp(s, payload)
    return save_mcp(db, s, auth[0].id, "mcp.created")

@app.put("/api/mcp-servers/{server_id}")
def update_mcp_server(server_id: int, payload: McpPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    s = find_mcp(db, server_id)
    before, client = s.identity, json.loads(s.config).get("client_id", "")
    with db.no_autoflush: apply_mcp(s, payload)
    if s.identity != before or json.loads(s.config)["client_id"] != client: db.execute(delete(McpAccount).where(McpAccount.server_id == s.id))
    return save_mcp(db, s, auth[0].id, "mcp.updated")

@app.delete("/api/mcp-servers/{server_id}")
def delete_mcp_server(server_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    db.delete(find_mcp(db, server_id))
    audit(db, auth[0].id, "mcp.deleted", f"mcp={server_id}"); db.commit()
    return {"ok": True}

@app.post("/api/mcp-servers/{server_id}/refresh")
async def refresh_mcp_server(server_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    """Load the tool list. Nothing is granted here, and grants of changed tools stop working."""
    s, actor = find_mcp(db, server_id), auth[0].id
    before, identity = {n: mcp.fingerprint(s, t) for n, t in mcp.catalog(s).items()}, s.identity
    db.expunge(s); db.rollback()  # No transaction stays open while the server is contacted.
    found, error = None, ""
    try:
        found = await mcp.list_tools(s, actor)
    except tools.ToolError as exc:
        error = str(exc)
    s = find_mcp(db, server_id)
    if s.identity != identity: fail(409, "The server's address changed meanwhile. Load its tools again.")
    s.error, s.checked_at = error, now()
    if found: s.protocol, s.tools, s.skipped = found[0], json.dumps(found[1]), json.dumps(found[2])
    audit(db, actor, "mcp.refreshed", f"mcp={s.id} {'failed' if error else f'tools={len(found[1])}'}"); db.commit()
    if error: fail(502, error)
    after = {n: mcp.fingerprint(s, t) for n, t in mcp.catalog(s).items()}
    return {**mcp_json(s), "changed": sorted(n for n in before if n in after and before[n] != after[n]), "removed": sorted(set(before) - set(after))}

# --- Personal accounts ------------------------------------------------------

def public_base(request):
    """The address this browser uses, which sign-in servers send it back to."""
    if EDGE.public:
        scheme, host, port = EDGE.public
        host = f"[{host}]" if ":" in host else host
        return f"{scheme}://{host}" + ("" if port == {"http": 80, "https": 443}[scheme] else f":{port}")
    return f"{request.url.scheme}://{request.url.netloc}"

@app.get(oauth.CLIENT_DOCUMENT)
def oauth_client(request: Request):
    """Describes this installation to sign-in servers that look clients up by address."""
    return oauth.client_document(public_base(request))

@app.get(oauth.CALLBACK)
def oauth_callback():
    # Session cookies are not sent on the way back from another site. The page loads first, then
    # finishes the sign-in with an ordinary verified request.
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

def oauth_servers(db):
    return [s for s in db.scalars(select(McpServer).where(McpServer.enabled == True).order_by(McpServer.id)) if oauth.uses_oauth(s)]

@app.get("/api/accounts")
def get_accounts(auth=Depends(current_auth), db: Session = Depends(db_session)):
    user_id, servers = auth[0].id, []
    for s in oauth_servers(db):
        account = db.get(McpAccount, (user_id, s.id))
        servers.append({"id": s.id, "name": s.name, "host": json.loads(s.config)["host"], "connected": oauth.connected(db, s, user_id), "error": account.error if account else ""})
    git = db.get(GitAccount, user_id)
    links = {link.bot_id: link for link in db.scalars(select(BotLink).where(BotLink.user_id == user_id))}
    return {"mcp": servers, "github": {"login": git.login} if git else None,
            "bots": [{"id": b.id, "name": b.name, "kind": b.kind, "username": b.username, "status": b.status, "linked": links[b.id].label or "Connected" if b.id in links else None}
                     for b in db.scalars(select(Bot).where(Bot.enabled == True).order_by(Bot.id))]}

def find_oauth(db, server_id):
    s = db.get(McpServer, server_id)
    if not s or not s.enabled or not oauth.uses_oauth(s): fail(404, "This MCP server does not use personal sign-in")
    return s

@app.post("/api/accounts/mcp/{server_id}/sign-in")
async def mcp_sign_in(server_id: int, request: Request, auth=Depends(current_auth), db: Session = Depends(db_session)):
    s, user_id, session_id = find_oauth(db, server_id), auth[0].id, auth[1].id
    identity, base = s.identity, public_base(request)
    db.expunge(s); db.rollback()
    try:
        address, client = await oauth.start(s, user_id, session_id, base)
    except tools.ToolError as exc:
        fail(502, str(exc))
    if client:  # Keep the registration, unless an administrator changed the server meanwhile.
        exclusive(db, LOCK_BOOTSTRAP)
        s = db.get(McpServer, server_id)
        if s and s.identity == identity:
            secret = json.loads(decrypt(s.encrypted_secret))
            secret.setdefault("oauth", {}).setdefault("clients", {})[base + oauth.CALLBACK] = client
            s.encrypted_secret = encrypt(json.dumps(secret))
        db.commit()
    return {"url": address}

@app.post("/api/accounts/mcp/finish")
async def mcp_finish(payload: SignInAnswer, auth=Depends(current_auth), db: Session = Depends(db_session)):
    user_id, session_id = auth[0].id, auth[1].id
    db.rollback()
    try:
        server_id = await oauth.finish(payload.state, payload.code, payload.iss, payload.error, user_id, session_id)
    except tools.ToolError as exc:
        fail(400, str(exc))
    audit(db, user_id, "mcp.signed_in", f"mcp={server_id}"); db.commit()
    return {"id": server_id, "name": db.get(McpServer, server_id).name}

@app.delete("/api/accounts/mcp/{server_id}")
async def mcp_sign_out(server_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    account = db.get(McpAccount, (auth[0].id, server_id))
    if not account: fail(404, "You are not signed in to that server")
    secret = account.encrypted_secret
    db.delete(account); audit(db, auth[0].id, "mcp.signed_out", f"mcp={server_id}"); db.commit()
    await oauth.revoke(secret)
    return {"ok": True}

@app.put("/api/accounts/github")
async def connect_github(payload: GitHubPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    user_id, token = auth[0].id, payload.token.strip()
    db.rollback()
    try:
        login = await github.check(token)
    except tools.ToolError as exc:
        fail(422, str(exc))
    account = db.get(GitAccount, user_id) or GitAccount(user_id=user_id)
    account.login, account.encrypted_secret, account.updated_at = login, encrypt(token), now()
    db.add(account); audit(db, user_id, "github.connected", f"login={login}"); db.commit()
    return {"login": login}

@app.delete("/api/accounts/github")
def disconnect_github(auth=Depends(current_auth), db: Session = Depends(db_session)):
    account = db.get(GitAccount, auth[0].id)
    if not account: fail(404, "GitHub is not connected")
    db.delete(account); audit(db, auth[0].id, "github.disconnected"); db.commit()
    return {"ok": True}

@app.post("/api/accounts/bots/{bot_id}/link")
def link_bot(bot_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    b = db.get(Bot, bot_id)
    if not b or not b.enabled: fail(404, "Bot not found")
    code = bots.new_code(b.id, auth[0].id)
    telegram = b.kind == "telegram" and re.fullmatch(r"[A-Za-z0-9_]+", b.username)
    return {"message": f"{'/' if b.kind == 'telegram' else '!'}link {code}", "url": f"https://t.me/{b.username}?start={code}" if telegram else None}

@app.delete("/api/accounts/bots/{bot_id}")
async def unlink_bot(bot_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    link = db.scalar(select(BotLink).where(BotLink.bot_id == bot_id, BotLink.user_id == auth[0].id))
    if not link: fail(404, "That chat is not connected")
    active = db.scalars(select(InboundEvent.run_id).where(InboundEvent.link_id == link.id, InboundEvent.status.in_(inbound.ACTIVE), InboundEvent.run_id.is_not(None))).all()
    db.delete(link); audit(db, auth[0].id, "bot.unlinked", f"bot={bot_id}"); db.commit()
    await inbound.stop_runs(active)
    return {"ok": True}

# --- Chat bots and webhook triggers -----------------------------------------

def bot_json(b):
    invite = f"https://discord.com/oauth2/authorize?client_id={b.cursor}&scope=bot&permissions=0" if b.kind == "discord" and b.cursor.isdigit() else None
    return {"id": b.id, "name": b.name, "kind": b.kind, "agent_id": b.agent_id, "enabled": b.enabled, "username": b.username, "status": b.status, "error": b.error, "invite": invite}

def save_bot(db, b, p, actor, action):
    if not db.get(Agent, p.agent_id): fail(422, "Choose an agent")
    token = p.token.strip()
    if token and not bots.TOKENS[p.kind].fullmatch(token): fail(422, f"That does not look like a {bots.KINDS[p.kind]} bot token")
    if not token and not b.id: fail(422, "Enter the bot token")
    old, moved = bots.secret(b) if b.id else "", b.id and b.agent_id != p.agent_id
    b.name, b.kind, b.agent_id, b.enabled, b.status, b.error = p.name, p.kind, p.agent_id, p.enabled, "", ""
    b.encrypted_secret = encrypt(json.dumps({"token": token or old}))  # New ciphertext also makes the connection restart.
    another = b.id and token and re.split(r"[:.]", token)[0] != re.split(r"[:.]", old)[0]
    if another: b.cursor = b.username = ""
    try:
        db.add(b); db.flush()
    except IntegrityError:
        db.rollback()
        fail(409, "A bot with that name already exists")
    if another: db.execute(delete(BotLink).where(BotLink.bot_id == b.id))  # The first part of a token names the bot.
    elif moved: db.execute(update(BotLink).where(BotLink.bot_id == b.id).values(chat_id=None))  # The new agent starts a new conversation.
    audit(db, actor, action, f"bot={b.id} kind={b.kind} agent={b.agent_id} enabled={b.enabled}"); db.commit()
    return bot_json(b)

def find_bot(db, bot_id):
    b = db.get(Bot, bot_id)
    if not b: fail(404, "Bot not found")
    return b

@app.get("/api/bots")
def get_bots(auth=Depends(auth_admin), db: Session = Depends(db_session)):
    return [bot_json(b) for b in db.scalars(select(Bot).order_by(Bot.id))]

@app.post("/api/bots", status_code=201)
def create_bot(payload: BotPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    return save_bot(db, Bot(), payload, auth[0].id, "bot.created")

@app.put("/api/bots/{bot_id}")
def update_bot(bot_id: int, payload: BotPayload, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    b = find_bot(db, bot_id)
    if b.kind != payload.kind: fail(422, "Create a new bot to change its type")
    with db.no_autoflush: return save_bot(db, b, payload, auth[0].id, "bot.updated")

@app.delete("/api/bots/{bot_id}")
async def delete_bot(bot_id: int, auth=Depends(auth_admin), db: Session = Depends(db_session)):
    b = find_bot(db, bot_id)
    active = db.scalars(select(InboundEvent.run_id).join(BotLink, BotLink.id == InboundEvent.link_id).where(BotLink.bot_id == b.id, InboundEvent.status.in_(inbound.ACTIVE), InboundEvent.run_id.is_not(None))).all()
    db.delete(b); audit(db, auth[0].id, "bot.deleted", f"bot={bot_id}"); db.commit()
    await inbound.stop_runs(active)
    return {"ok": True}

def trigger_json(db, t):
    secret = json.loads(decrypt(t.encrypted_secret))
    events = db.scalars(select(InboundEvent).where(InboundEvent.trigger_id == t.id).order_by(InboundEvent.id.desc()).limit(5)).all()
    return {"id": t.id, "name": t.name, "agent_id": t.agent_id, "prompt": t.prompt, "enabled": t.enabled, "path": f"/hooks/{secret['token']}", "signed": bool(secret["signing"]),
            "events": [{"id": e.id, "status": e.status, "error": e.error, "chat_id": e.chat_id, "created_at": utc(e.created_at), "finished": bool(e.finished_at)} for e in events]}

def own_trigger(db, trigger_id, user_id):
    t = db.get(Trigger, trigger_id)
    if not t or t.user_id != user_id: fail(404, "Trigger not found")
    return t

def seal_trigger(t, token, signing):
    t.token_hash, t.encrypted_secret = token_hash(token), encrypt(json.dumps({"token": token, "signing": signing}))

def apply_trigger(db, t, p):
    agent = db.get(Agent, p.agent_id)
    if not agent or (not agent.enabled and agent.id != t.agent_id): fail(422, "Choose an active agent")
    saved = json.loads(decrypt(t.encrypted_secret)) if t.encrypted_secret else {"token": secrets.token_urlsafe(32), "signing": ""}
    t.name, t.agent_id, t.prompt, t.enabled = p.name, p.agent_id, p.prompt, p.enabled
    seal_trigger(t, saved["token"], p.signing_secret or ("" if p.clear_signing else saved["signing"]))

@app.get("/api/triggers")
def get_triggers(auth=Depends(current_auth), db: Session = Depends(db_session)):
    return [trigger_json(db, t) for t in db.scalars(select(Trigger).where(Trigger.user_id == auth[0].id).order_by(Trigger.id)).all()]

@app.post("/api/triggers", status_code=201)
def create_trigger(payload: TriggerPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    if db.scalar(select(func.count(Trigger.id)).where(Trigger.user_id == auth[0].id)) >= MAX_TRIGGERS: fail(409, f"You can have up to {MAX_TRIGGERS} triggers")
    t = Trigger(user_id=auth[0].id)
    apply_trigger(db, t, payload)
    db.add(t); db.flush(); audit(db, auth[0].id, "trigger.created", f"trigger={t.id} agent={t.agent_id}"); db.commit()
    return trigger_json(db, t)

@app.put("/api/triggers/{trigger_id}")
def update_trigger(trigger_id: int, payload: TriggerPayload, auth=Depends(current_auth), db: Session = Depends(db_session)):
    t = own_trigger(db, trigger_id, auth[0].id)
    apply_trigger(db, t, payload)
    audit(db, auth[0].id, "trigger.updated", f"trigger={t.id} enabled={t.enabled}"); db.commit()
    return trigger_json(db, t)

@app.post("/api/triggers/{trigger_id}/new-address")
def renew_trigger(trigger_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    t = own_trigger(db, trigger_id, auth[0].id)
    seal_trigger(t, secrets.token_urlsafe(32), json.loads(decrypt(t.encrypted_secret))["signing"])
    audit(db, auth[0].id, "trigger.address_changed", f"trigger={t.id}"); db.commit()
    return trigger_json(db, t)

@app.delete("/api/triggers/{trigger_id}")
async def delete_trigger(trigger_id: int, auth=Depends(current_auth), db: Session = Depends(db_session)):
    t = own_trigger(db, trigger_id, auth[0].id)
    audit(db, auth[0].id, "trigger.deleted", f"trigger={t.id}")
    await inbound.remove_trigger(db, t)
    return {"ok": True}

@app.post("/hooks/{token}", status_code=202)
async def receive_hook(token: str, request: Request, db: Session = Depends(db_session)):
    """Queue a run and answer at once. The address is the credential; a signing secret adds a second check."""
    t = db.scalar(select(Trigger).where(Trigger.token_hash == token_hash(token)))
    if not t or not t.enabled or not db.get(User, t.user_id).enabled: fail(404, "Not found")
    trigger_id = t.id
    db.rollback()  # Do not hold a transaction while the sender uploads.
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > inbound.MAX_BODY: fail(413, f"Send at most {inbound.MAX_BODY:,} bytes")
    t = db.get(Trigger, trigger_id)
    if not t: fail(404, "Not found")
    signing = json.loads(decrypt(t.encrypted_secret))["signing"]
    if signing and not inbound.signed(signing, body, request.headers): fail(401, "Missing or wrong signature")
    if request.headers.get("x-github-event") == "ping": return {"status": "ready"}
    try:
        return {"status": "queued" if inbound.accept(db, t, body, request.headers) else "duplicate"}
    except inbound.Refused as exc:
        raise HTTPException(exc.status, str(exc), headers={"Retry-After": "60"})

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

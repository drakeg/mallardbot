"""Personal sign-in to MCP servers: OAuth 2.1 authorization code flow with PKCE.

Each person signs in with their own account, so a tool call has that person's access and nobody
else's. The server's own metadata says where to sign in, which makes every address here untrusted:
connections are pinned after a DNS check, never follow redirects, and a public MCP server cannot
point at this installation's private network.
"""
import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import quote
import httpx
from .connectors import target
from .db import SessionLocal, McpAccount, McpServer, now
from .security import decrypt, encrypt
from .tools import ToolError, is_public

CALLBACK = "/oauth/mcp/callback"
CLIENT_DOCUMENT = "/oauth/client.json"
TIMEOUT = 20
MAX_BYTES = 500_000
SIGN_IN_SECONDS = 600
MAX_PENDING = 500
EARLY = 60  # Refresh this many seconds before a token expires.
TOKEN = re.compile(r"[\x21-\x7e]{1,20000}")
PENDING: dict[str, "Pending"] = {}
LOCKS = defaultdict(asyncio.Lock)

class SignInNeeded(ToolError):
    """The person has to connect their account, or connect it again."""

def sign_in_message(server):
    return f"Sign in to {server.name} under Settings, Your connected accounts, then ask again."

def uses_oauth(server):
    return json.loads(server.config or "{}").get("auth") == "oauth"

@dataclass
class Pending:
    """One sign-in in progress. Held in memory only: a restart means starting it again."""
    user_id: int
    session_id: int
    server_id: int
    identity: str
    verifier: str
    redirect: str
    client: dict
    meta: dict
    resource: str
    scope: str
    local: bool
    expires: float = field(default_factory=lambda: time.monotonic() + SIGN_IN_SECONDS)

# --- HTTP ------------------------------------------------------------------

async def request(method, url, local, **options):
    """(status, headers, JSON object or {}). local allows private addresses, for an MCP server that is itself private."""
    parsed, host, ip = await target(url, "sign-in server")
    if not local and not is_public(ip):
        raise ToolError("The MCP server pointed its sign-in at a private address")
    headers = {"Host": parsed.netloc.decode("ascii"), "Accept": "application/json", "User-Agent": "MallardBot/0.6", **options.pop("headers", {})}
    try:
        async with asyncio.timeout(TIMEOUT), httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, follow_redirects=False) as client:
            response = await client.send(client.build_request(method, parsed.copy_with(host=ip), headers=headers, extensions={"sni_hostname": host}, **options), stream=True)
            try:
                raw = bytearray()
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    async for chunk in response.aiter_bytes():
                        raw += chunk
                        if len(raw) > MAX_BYTES: raise ToolError("The sign-in server's answer is too large")
            finally:
                await response.aclose()
    except (httpx.HTTPError, TimeoutError, OSError):
        raise ToolError("Could not reach the sign-in server")
    try: data = json.loads(bytes(raw))
    except ValueError: data = {}
    return response.status_code, response.headers, data if isinstance(data, dict) else {}

def challenge(headers):
    """The parameters of a WWW-Authenticate: Bearer header."""
    return {name.lower(): quoted or plain for name, quoted, plain in
        re.findall(r'([A-Za-z_]+)=(?:"([^"]*)"|([^\s,"]+))', headers.get("www-authenticate", ""))}

def union(*scopes):
    return " ".join(dict.fromkeys(s for scope in scopes for s in (scope or "").split()))

# --- Discovery -------------------------------------------------------------

def origin(url):
    return f"{url.scheme}://{url.netloc.decode('ascii')}"

def same_issuer(a, b):
    """Exact, except that a bare origin may have a trailing slash (RFC 8414)."""
    return a == b or (httpx.URL(b).path == "/" and a.rstrip("/") == b.rstrip("/"))

def text(value):
    return value if isinstance(value, str) else ""

def words(value):
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []

async def discover(url, local):
    """(authorization server metadata, resource, scopes) for an MCP server's address."""
    server = httpx.URL(url)
    path = server.path.rstrip("/")
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}
    _, headers, _ = await request("POST", url, local, json=body, headers={"Accept": "application/json, text/event-stream"})
    asked = challenge(headers)
    well_known = origin(server) + "/.well-known/oauth-protected-resource"
    resource, issuer, scopes = str(server.copy_with(fragment=None)), origin(server), asked.get("scope", "")
    for address in dict.fromkeys(filter(None, (asked.get("resource_metadata"), well_known + path if path else "", well_known))):
        status, _, found = await request("GET", address, local)
        if status != 200 or not words(found.get("authorization_servers")): continue
        named = text(found.get("resource"))
        try: parent = httpx.URL(named)
        except httpx.InvalidURL: parent = None
        base = parent.path.rstrip("/") if parent else ""
        if not parent or origin(parent) != origin(server) or not (path == base or path.startswith(base + "/")):
            raise ToolError("The sign-in details belong to a different MCP server")
        resource, issuer = named, found["authorization_servers"][0]
        scopes = scopes or " ".join(words(found.get("scopes_supported")))
        break
    try: at = httpx.URL(issuer)
    except httpx.InvalidURL: raise ToolError("The MCP server named an invalid sign-in server")
    base, path = origin(at), at.path.rstrip("/")
    places = [f"{base}/.well-known/oauth-authorization-server{path}", f"{base}/.well-known/openid-configuration{path}"]
    if path: places.append(f"{base}{path}/.well-known/openid-configuration")
    for address in places:
        status, _, meta = await request("GET", address, local)
        if status == 200 and meta: break
    else:
        raise ToolError("This MCP server does not publish OAuth sign-in details. Use an access token instead.")
    if not same_issuer(text(meta.get("issuer")), issuer): raise ToolError("The sign-in server's details do not match its address")
    if "S256" not in words(meta.get("code_challenge_methods_supported")): raise ToolError("The sign-in server does not support PKCE, which MallardBot requires")
    for name in ("authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint"):
        value = text(meta.get(name))
        try: parsed = httpx.URL(value)
        except httpx.InvalidURL: raise ToolError("The sign-in server published an invalid address")
        if not value and name in ("authorization_endpoint", "token_endpoint"): raise ToolError("The sign-in server's details are incomplete")
        if value and (parsed.scheme not in ("https", "http") or not parsed.host or parsed.userinfo or (parsed.scheme == "http" and not local)):
            raise ToolError("The sign-in server must use https")
    if "offline_access" in words(meta.get("scopes_supported")): scopes = union(scopes, "offline_access")
    return meta, resource, scopes

# --- Client identity -------------------------------------------------------

def client_document(base):
    return {"client_id": base + CLIENT_DOCUMENT, "client_name": "MallardBot", "client_uri": base, "redirect_uris": [base + CALLBACK],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "none"}

def auth_method(meta, secret):
    offered = words(meta.get("token_endpoint_auth_methods_supported")) or ["client_secret_basic"]
    if not secret: return "none"
    return "client_secret_basic" if "client_secret_basic" in offered else "client_secret_post"

async def client_for(saved, meta, base, local, scopes):
    """This installation's identity at the sign-in server, and whether it is a new registration worth keeping."""
    redirect = base + CALLBACK
    if saved.get("client_id"):  # Entered by an administrator.
        return {"client_id": saved["client_id"], "client_secret": saved.get("client_secret", ""), "method": auth_method(meta, saved.get("client_secret"))}, False
    if meta.get("client_id_metadata_document_supported") is True and base.startswith("https://"):
        return {"client_id": base + CLIENT_DOCUMENT, "client_secret": "", "method": "none"}, False
    known = saved.get("clients", {}).get(redirect)
    if known and known["issuer"] == meta["issuer"] and not (known["expires"] and known["expires"] < time.time()) \
            and set(scopes.split()) <= set(known["scope"].split()): return known, False  # Some servers only allow the scopes a client registered with.
    if not meta.get("registration_endpoint"):
        raise ToolError(f"This sign-in server needs MallardBot to be registered first. An administrator must register {redirect} there and enter the client ID in the MCP server's settings.")
    offered = words(meta.get("token_endpoint_auth_methods_supported"))
    method = next((m for m in ("none", "client_secret_basic", "client_secret_post") if m in offered), "client_secret_basic")
    host = httpx.URL(base).host
    details = {k: v for k, v in client_document(base).items() if k not in ("client_id", "client_uri")}
    status, _, found = await request("POST", meta["registration_endpoint"], local, json={**details, "token_endpoint_auth_method": method, **({"scope": scopes} if scopes else {}),
        "application_type": "native" if host in ("localhost", "127.0.0.1", "::1") else "web"})
    if status not in (200, 201) or not text(found.get("client_id")):
        raise ToolError(f"The sign-in server did not accept {redirect} as a return address (HTTP {status}). Many only accept https or localhost addresses.")
    expires = found.get("client_secret_expires_at")
    return {"issuer": meta["issuer"], "scope": scopes, "client_id": found["client_id"], "client_secret": text(found.get("client_secret")),
        "method": text(found.get("token_endpoint_auth_method")) or method, "expires": expires if isinstance(expires, (int, float)) else 0}, True

async def token_request(endpoint, client, local, form):
    headers, form = {}, dict(form)
    if client["method"] == "client_secret_basic" and client["client_secret"]:
        pair = f"{quote(client['client_id'], safe='')}:{quote(client['client_secret'], safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    else:
        form["client_id"] = client["client_id"]
        if client["method"] == "client_secret_post": form["client_secret"] = client["client_secret"]
    return await request("POST", endpoint, local, data=form, headers=headers)

def token_values(found, scope, refresh=""):
    if not TOKEN.fullmatch(text(found.get("access_token"))) or text(found.get("token_type")).lower() != "bearer":
        raise ToolError("The sign-in server did not return a usable token")
    lifetime = found.get("expires_in")
    try: expires = time.time() + max(0, int(lifetime)) if lifetime is not None else 0  # 0: not stated.
    except (TypeError, ValueError, OverflowError): expires = 0
    return {"access": found["access_token"], "refresh": text(found.get("refresh_token")) or refresh, "expires": expires, "scope": text(found.get("scope")) or scope}

# --- Signing in and out ----------------------------------------------------

async def start(server, user_id, session_id, base):
    """Returns (address to open in the browser, new client registration or None)."""
    secret = json.loads(decrypt(server.encrypted_secret))
    _, _, ip = await target(secret["url"], "MCP server")
    local = not is_public(ip)
    meta, resource, scopes = await discover(secret["url"], local)
    with SessionLocal() as db:
        account = db.get(McpAccount, (user_id, server.id))
        if account: scopes = union(scopes, json.loads(decrypt(account.encrypted_secret)).get("want", ""))
    client, new = await client_for(secret.get("oauth", {}), meta, base, local, scopes)
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    for key in [k for k, p in PENDING.items() if p.expires < time.monotonic()]: del PENDING[key]
    if len(PENDING) >= MAX_PENDING: raise ToolError("Too many sign-ins in progress. Try again in a few minutes.")
    PENDING[state] = Pending(user_id, session_id, server.id, server.identity, verifier, base + CALLBACK, client, meta, resource, scopes, local)
    proof = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": base + CALLBACK, "state": state,
        "code_challenge": proof, "code_challenge_method": "S256", "resource": resource}
    if scopes: params["scope"] = scopes
    if "offline_access" in scopes.split(): params["prompt"] = "consent"
    return str(httpx.URL(meta["authorization_endpoint"]).copy_merge_params(params)), client if new else None

async def finish(state, code, issuer, error, user_id, session_id):
    """Exchange the code. Only the browser session that began the sign-in can complete it. Returns the server id."""
    pending = PENDING.get(state)
    if not pending or pending.expires < time.monotonic() or (pending.user_id, pending.session_id) != (user_id, session_id):
        raise ToolError("This sign-in expired or was started elsewhere. Start it again from Settings.")
    del PENDING[state]  # One use, whatever happens next.
    if (issuer and not same_issuer(issuer, pending.meta["issuer"])) or (not issuer and pending.meta.get("authorization_response_iss_parameter_supported") is True):
        raise ToolError("The answer came from a different sign-in server. Nothing was saved.")
    if error or not code: raise ToolError("Sign-in was cancelled or refused")
    status, _, found = await token_request(pending.meta["token_endpoint"], pending.client, pending.local,
        {"grant_type": "authorization_code", "code": code, "redirect_uri": pending.redirect, "code_verifier": pending.verifier, "resource": pending.resource})
    if status != 200: raise ToolError(f"The sign-in server refused to finish (HTTP {status}). Try again.")
    secret = {**token_values(found, pending.scope), "client": pending.client, "resource": pending.resource, "local": pending.local,
        "endpoint": pending.meta["token_endpoint"], "revoke": text(pending.meta.get("revocation_endpoint"))}
    with SessionLocal() as db:
        server = db.get(McpServer, pending.server_id)
        if not server or server.identity != pending.identity: raise ToolError("An administrator changed this MCP server meanwhile. Start again.")
        account = db.get(McpAccount, (user_id, server.id)) or McpAccount(user_id=user_id, server_id=server.id)
        account.identity, account.encrypted_secret, account.error, account.updated_at = server.identity, encrypt(json.dumps(secret)), "", now()
        db.add(account)
        db.commit()
    return pending.server_id

async def revoke(encrypted):
    """Ask the sign-in server to end the tokens. Failure does not matter: they are deleted here anyway."""
    secret = json.loads(decrypt(encrypted))
    if not secret.get("revoke"): return
    for kind in ("refresh", "access"):
        if secret.get(kind):
            try: await token_request(secret["revoke"], secret["client"], secret["local"], {"token": secret[kind], "token_type_hint": kind + "_token"})
            except ToolError: return

# --- Using a sign-in -------------------------------------------------------

def connected(db, server, user_id):
    account = db.get(McpAccount, (user_id, server.id))
    return bool(account and account.identity == server.identity and not account.error)

async def access_token(server, user_id, rejected=None):
    """The person's current token. rejected is a token the server just refused, so it is replaced even if it looks valid."""
    # Shielded: a stopped run must not lose a refresh token the sign-in server already replaced.
    return await asyncio.shield(asyncio.create_task(_access_token(server, user_id, rejected)))

async def _access_token(server, user_id, rejected):
    async with LOCKS[user_id, server.id]:
        with SessionLocal() as db:
            if not connected(db, server, user_id): raise SignInNeeded(sign_in_message(server))
            stored = db.get(McpAccount, (user_id, server.id)).encrypted_secret
        secret = json.loads(decrypt(stored))
        expired = secret["expires"] and secret["expires"] - EARLY < time.time()
        if secret["access"] != rejected and not expired: return secret["access"]
        problem = "" if secret["refresh"] else "The sign-in expired."
        if not problem:
            status, _, found = await token_request(secret["endpoint"], secret["client"], secret["local"],
                {"grant_type": "refresh_token", "refresh_token": secret["refresh"], "resource": secret["resource"]})
            if status in (408, 429) or status >= 500: raise ToolError(f"The sign-in server is unavailable (HTTP {status}). Try again later.")
            if status == 200: secret.update(token_values(found, secret["scope"], secret["refresh"]))
            else: problem = "The sign-in was ended by the server."
        with SessionLocal() as db:
            account = db.get(McpAccount, (user_id, server.id))
            if account and account.encrypted_secret == stored:  # Not if they signed in again or out meanwhile.
                account.error, account.updated_at = problem, now()
                if not problem: account.encrypted_secret = encrypt(json.dumps(secret))
                db.commit()
            elif not problem: problem = "changed"
        if problem: raise SignInNeeded(sign_in_message(server))
        return secret["access"]

def want_scope(server, user_id, scope):
    """Remember access the server asked for, so that signing in again requests it."""
    with SessionLocal() as db:
        account = db.get(McpAccount, (user_id, server.id))
        if not account: return
        secret = json.loads(decrypt(account.encrypted_secret))
        secret["want"] = union(secret.get("want"), secret["scope"], scope)[:4000]
        account.encrypted_secret = encrypt(json.dumps(secret))
        db.commit()

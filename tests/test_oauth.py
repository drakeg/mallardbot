"""Personal sign-in to MCP servers: each person's own access, refresh, and refusal of anything that does not match."""
import asyncio, json, socket, subprocess, sys, time
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import httpx, pytest, sqlalchemy as sa
from app import mcp, oauth, tools
from fake_oauth import serve_oauth
from live import User
from test_mcp import agent, ask, decide, env, grant  # noqa: F401 (env is a fixture)

def add(env, name, remote, status=201, **extra):
    return env.owner.call("POST", "/api/mcp-servers", status, json={"name": name, "url": remote.url, "auth": "oauth", **extra})

def visit(user, s):
    """Follow the sign-in as a browser would. Returns what the sign-in server sent back."""
    url = user.call("POST", f"/api/accounts/mcp/{s['id']}/sign-in")["url"]
    r = httpx.get(url); assert r.status_code == 302, r.text
    back = urlparse(r.headers["location"]); assert back.path == "/oauth/mcp/callback"
    page = user.http.get(r.headers["location"]); assert page.status_code == 200 and "app.js" in page.text
    return {k: v[0] for k, v in parse_qs(back.query).items()}

def sign_in(user, s, status=200): return user.call("POST", "/api/accounts/mcp/finish", status, json=visit(user, s))
def account(user, s): return next(a for a in user.call("GET", "/api/accounts")["mcp"] if a["id"] == s["id"])

def use(user, s, agent_id, query="boats"):
    chat = user.chat(agent_id); ask(user, chat, s, "tickets.find", query=query)
    call = user.calls(chat)[0]
    if call["status"] == "pending": decide(user, call); user.run(f"/api/chats/{chat}/resume")
    return user.calls(chat)[0]

def ready(env, name, remote):
    s = add(env, name, remote); remote.login = "owner-login"; sign_in(env.owner, s)
    s = env.owner.call("POST", f"/api/mcp-servers/{s['id']}/refresh")
    return s, agent(env, grant(s, "tickets.find"))["id"]

def test_each_person_uses_their_own_account(env):
    remote = serve_oauth(); s = add(env, "Own access", remote)
    assert "Sign in to Own access" in env.owner.call("POST", f"/api/mcp-servers/{s['id']}/refresh", 502)["detail"]
    s, a = ready(env, "Own access 2", remote)
    call = use(env.mate, s, a)  # Not signed in: explained at once, with nothing to approve and nothing sent.
    assert call["status"] == "error" and "Your connected accounts" in call["result"] and not remote.called
    remote.login = "mate-login"; assert sign_in(env.mate, s)["name"] == "Own access 2"
    assert account(env.mate, s)["connected"] and use(env.mate, s, a)["status"] == "done" and remote.logins[-1] == "mate-login"
    assert use(env.owner, s, a)["status"] == "done" and remote.logins[-1] == "owner-login"
    assert remote.registered == 1  # One registration for this installation, not one per person.
    exposed = json.dumps([env.owner.call("GET", "/api/mcp-servers"), env.mate.call("GET", "/api/accounts"), env.owner.call("GET", "/api/audit")])
    with env.db.connect() as c: stored = str(c.execute(sa.text("SELECT * FROM mcp_accounts")).all())
    assert not any(t in exposed + stored for t in [*remote.access, *remote.refresh])
    env.mate.call("DELETE", f"/api/accounts/mcp/{s['id']}")
    assert "mate-login" not in [*remote.access.values(), *remote.refresh.values()]  # Ended there too.
    assert use(env.mate, s, a)["status"] == "error" and use(env.owner, s, a)["status"] == "done"

def test_expired_and_refused_tokens_are_renewed_once(env):
    remote = serve_oauth(lifetime=1, methods=["client_secret_basic"]); s, a = ready(env, "Renew", remote)
    before = set(remote.access); assert use(env.owner, s, a)["status"] == "done" and set(remote.access) > before
    remote.lifetime = 3600; use(env.owner, s, a)
    remote.access.clear(); count = len(remote.called)  # Ended early by the server.
    assert use(env.owner, s, a)["status"] == "done" and len(remote.called) == count + 1
    remote.access.clear(); remote.refresh.clear()
    call = use(env.owner, s, a); assert call["status"] == "error" and "Sign in to Renew" in call["result"]
    assert not account(env.owner, s)["connected"] and account(env.owner, s)["error"]
    sign_in(env.owner, s); assert use(env.owner, s, a)["status"] == "done"
    remote.scope_error = True; assert "needs more access" in use(env.owner, s, a)["result"]
    url = env.owner.call("POST", f"/api/accounts/mcp/{s['id']}/sign-in")["url"]
    assert parse_qs(urlparse(url).query)["scope"] == ["tickets offline_access admin"]

def test_answers_are_bound_to_the_browser_that_asked(env):
    remote = serve_oauth(); s = add(env, "Bound", remote)
    answer = visit(env.owner, s)
    env.mate.call("POST", "/api/accounts/mcp/finish", 400, json=answer)  # Someone else's sign-in.
    again = User(env.server, "/api/login", {"username": "owner", "password": "safe-password-1234"})
    again.call("POST", "/api/accounts/mcp/finish", 400, json=answer)  # The same person in another browser.
    env.owner.call("POST", "/api/accounts/mcp/finish", 400, json={**answer, "state": "made-up"})
    assert "different sign-in server" in env.owner.call("POST", "/api/accounts/mcp/finish", 400, json={**answer, "iss": "https://evil.example"})["detail"]
    env.owner.call("POST", "/api/accounts/mcp/finish", 400, json=answer)  # Used up by the failed attempt.
    answer = visit(env.owner, s); del answer["iss"]
    env.owner.call("POST", "/api/accounts/mcp/finish", 400, json=answer)
    assert "cancelled" in env.owner.call("POST", "/api/accounts/mcp/finish", 400, json={**visit(env.owner, s), "error": "access_denied"})["detail"]
    answer = visit(env.owner, s); no_csrf = dict(env.owner.http.headers); del no_csrf["x-csrf-token"]
    assert httpx.post(env.server.url + "/api/accounts/mcp/finish", json=answer, cookies=env.owner.http.cookies).status_code == 403
    env.owner.call("POST", "/api/accounts/mcp/finish", json=answer)

@pytest.mark.parametrize("options,message", [
    ({"resource": "https://other.example/mcp"}, "different MCP server"), ({"meta": {"issuer": "https://evil.example"}}, "do not match"),
    ({"meta": {"code_challenge_methods_supported": ["plain"]}}, "PKCE"), ({"meta": {"authorization_endpoint": "javascript:alert(1)"}}, "https"),
    ({"meta": {"registration_endpoint": None}}, "enter the client ID"), ({"meta": {"token_endpoint": None}}, "incomplete")])
def test_bad_sign_in_details_are_refused(env, options, message):
    s = add(env, f"Bad {message}", serve_oauth(**options))
    assert message in env.owner.call("POST", f"/api/accounts/mcp/{s['id']}/sign-in", 502)["detail"]

def test_administrator_changes_end_sign_ins(env):
    remote = serve_oauth(); s, a = ready(env, "Changed", remote); path = f"/api/mcp-servers/{s['id']}"
    env.mate.call("POST", "/api/mcp-servers", 403, json={"name": "xx", "url": remote.url, "auth": "oauth"})
    answer = visit(env.mate, s)
    assert env.owner.call("PUT", path, json={"name": "Changed", "auth": "oauth"})["tools"] and account(env.owner, s)["connected"]
    env.owner.call("PUT", path, json={"name": "Changed", "url": serve_oauth().url, "auth": "oauth"})
    assert not account(env.owner, s)["connected"]
    env.mate.call("POST", "/api/accounts/mcp/finish", 400, json=answer)
    remote.clients["fixed"] = {"redirect_uris": [env.server.url + "/oauth/mcp/callback"], "client_secret": "x"}
    saved = env.owner.call("PUT", path, json={"name": "Changed", "url": remote.url, "auth": "oauth", "client_id": "fixed", "client_secret": "typed-secret"})
    assert saved["client_id"] == "fixed" and saved["has_client_secret"] and "typed-secret" not in json.dumps(saved)
    assert "client_id=fixed" in env.owner.call("POST", f"/api/accounts/mcp/{s['id']}/sign-in")["url"]
    env.owner.call("PUT", path, json={"name": "Changed", "auth": "token"})  # Back to a shared token: grants need review.
    assert not any(g["active"] for x in env.owner.call("GET", "/api/agents") if x["id"] == a for g in x["mcp_tools"])
    env.owner.call("POST", f"/api/accounts/mcp/{s['id']}/sign-in", 404)

def test_public_server_cannot_point_at_the_private_network(monkeypatch):
    async def private(host, port): return ["10.0.0.5"]
    monkeypatch.setattr(tools, "resolve", private)
    with pytest.raises(tools.ToolError, match="private address"): asyncio.run(oauth.request("GET", "https://idp.example/x", False))
    assert oauth.challenge({"www-authenticate": 'Bearer realm="a, b", scope="x y", error=insufficient_scope'}) == {"realm": "a, b", "scope": "x y", "error": "insufficient_scope"}

def test_client_document_describes_this_address(env):
    found = httpx.get(env.server.url + oauth.CLIENT_DOCUMENT).json()
    assert found["client_id"] == env.server.url + oauth.CLIENT_DOCUMENT and found["redirect_uris"] == [env.server.url + oauth.CALLBACK]

def test_official_sdk_sign_in(env):
    with socket.socket() as sock: sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(Path(__file__).parent / "sdk_oauth_server.py"), str(port)], stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try: socket.create_connection(("127.0.0.1", port), 1).close(); break
            except OSError: time.sleep(.1)
        class Remote: url = f"http://127.0.0.1:{port}/mcp"
        s = add(env, "SDK sign-in", Remote); sign_in(env.owner, s)
        s = env.owner.call("POST", f"/api/mcp-servers/{s['id']}/refresh")
        a = agent(env, grant(s, "whoami"))["id"]; chat = env.owner.chat(a)
        ask(env.owner, chat, s, "whoami"); decide(env.owner, env.owner.calls(chat)[0]); env.owner.run(f"/api/chats/{chat}/resume")
        assert env.owner.calls(chat)[0]["result"].startswith("client ")
    finally: proc.kill(); proc.wait()

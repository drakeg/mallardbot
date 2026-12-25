"""MCP connections: both protocol generations, grants, approval, and what happens when a server changes."""
import json, socket, subprocess, sys, time
from pathlib import Path
import pytest, sqlalchemy as sa
from app import mcp
from fake_mcp import serve_mcp
from fake_model import serve
from live import Server, User

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    server, model = Server(tmp_path_factory.mktemp("mcp")), serve()
    owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": model.url})["id"]
    owner.call("POST", "/api/users", 201, json={"username": "mate", "password": "member-password-1"})
    class E: pass
    e = E(); e.server, e.model, e.owner = server, model, owner
    e.mate = User(server, "/api/login", {"username": "mate", "password": "member-password-1"})
    e.base = {"name": "Agent", "instructions": "Help", "provider_id": provider, "model": "m"}
    e.db = sa.create_engine(server.database)
    yield e
    server.kill()

def connect(env, name, remote, **extra):
    s = env.owner.call("POST", "/api/mcp-servers", 201, json={"name": name, "url": remote.url, "token": remote.token, **extra})
    return env.owner.call("POST", f"/api/mcp-servers/{s['id']}/refresh")

def grant(s, *names): return [{"server_id": s["id"], "tool": t["name"], "fingerprint": t["fingerprint"]} for t in s["tools"] if t["name"] in names]
def agent(env, grants, **extra): return env.owner.call("POST", "/api/agents", 201, json={**env.base, "mcp_tools": grants, **extra})
def ask(user, chat, s, tool, **args): return user.send(chat, f"TOOL {mcp.exposed(s['id'], tool)} {json.dumps(args)}")
def decide(user, call, approve=True, status=200, **extra): return user.call("POST", f"/api/tool-calls/{call['id']}/decision", status, json={"approve": approve, **extra})

@pytest.mark.parametrize("era", ["modern", "legacy"])
def test_grant_approval_and_call(env, era):
    remote = serve_mcp(era, token="super-secret-token")
    s = connect(env, f"Desk {era}", remote)
    assert [t["name"] for t in s["tools"]] == ["tickets.find", "slow"] and len(s["skipped"]) == 2
    assert s["protocol"] == ("2026-07-28" if era == "modern" else "2025-06-18")
    a = agent(env, grant(s, "tickets.find"))
    chat = env.mate.chat(a["id"])
    assert ask(env.mate, chat, s, "tickets.find", query="boats", region="Zürich")[-1]["status"] == "awaiting_approval"
    offered = [t["function"] for t in env.model.seen[-1]["body"]["tools"]]
    assert [t["name"] for t in offered] == [mcp.exposed(s["id"], "tickets.find")] and offered[0]["parameters"]["required"] == ["query"]
    call = env.mate.calls(chat)[0]
    assert call["status"] == "pending" and call["label"] == f"Desk {era} › tickets.find" and not remote.called  # readOnlyHint does not skip approval.
    assert not call["can_allow_workspace"]
    decide(env.mate, call, status=422, allow_workspace=True)
    decide(env.owner, call, status=404)
    decide(env.mate, call); env.mate.run(f"/api/chats/{chat}/resume")
    assert len(remote.called) == 1 and remote.called[0]["arguments"] == {"query": "boats", "region": "Zürich"}
    assert env.mate.calls(chat)[0]["result"] == "Found 2 for boats\n[image content is not shown]"
    sent = remote.seen[-1]["headers"]
    if era == "modern":
        assert sent["mcp-method"] == "tools/call" and sent["mcp-name"] == "tickets.find" and sent["mcp-param-region"].startswith("=?base64?")
        assert "initialize" not in [r["method"] for r in remote.seen]
    else: assert sent["mcp-session-id"] == "session-1" and sent["mcp-protocol-version"] == "2025-06-18" and remote.ended
    ask(env.mate, chat, s, "tickets.find", query="again")  # Approval never carries over.
    call = env.mate.calls(chat)[-1]; assert call["status"] == "pending"
    decide(env.mate, call, approve=False); env.mate.run(f"/api/chats/{chat}/resume")
    assert len(remote.called) == 1

def test_ungranted_tools_and_missing_arguments_are_refused(env):
    s = connect(env, "Partial", serve_mcp())
    chat = env.owner.chat(agent(env, grant(s, "tickets.find"))["id"])
    ask(env.owner, chat, s, "slow"); ask(env.owner, chat, s, "tickets.find", region="x")
    assert [c["status"] for c in env.owner.calls(chat)] == ["denied", "error"]
    chat = env.owner.chat(agent(env, None)["id"])
    ask(env.owner, chat, s, "tickets.find", query="x")
    assert env.owner.calls(chat)[0]["status"] == "denied" and "tools" not in env.model.seen[-1]["body"]

@pytest.mark.parametrize("change", ["definition", "address", "disabled", "deleted", "grant"])
def test_approval_does_not_survive_a_change(env, change):
    remote, other = serve_mcp(), serve_mcp()
    s = connect(env, f"Change {change}", remote); path = f"/api/mcp-servers/{s['id']}"
    a = agent(env, grant(s, "tickets.find")); chat = env.owner.chat(a["id"])
    ask(env.owner, chat, s, "tickets.find", query="x")
    decide(env.owner, env.owner.calls(chat)[0])
    if change == "definition":
        remote.tools[0]["description"] = "Now deletes tickets"
        assert env.owner.call("POST", path + "/refresh")["changed"] == ["tickets.find"]
        env.owner.call("PUT", f"/api/agents/{a['id']}", 409, json={**env.base, "mcp_tools": a["mcp_tools"]})  # The old fingerprint cannot be granted again.
    elif change == "address":
        env.owner.call("PUT", path, json={"name": s["name"], "url": other.url})
        s = env.owner.call("POST", path + "/refresh")
    elif change == "disabled": env.owner.call("PUT", path, json={"name": s["name"], "enabled": False})
    elif change == "deleted": env.owner.call("DELETE", path)
    else: env.owner.call("PUT", f"/api/agents/{a['id']}", json={**env.base, "mcp_tools": []})
    current = next(x for x in env.owner.call("GET", "/api/agents") if x["id"] == a["id"])
    assert not any(g["active"] for g in current["mcp_tools"])
    if change == "address":  # Even a new grant of the same tool does not revive the old approval.
        env.owner.call("PUT", f"/api/agents/{a['id']}", json={**env.base, "mcp_tools": grant(s, "tickets.find")})
    env.owner.run(f"/api/chats/{chat}/resume")
    assert env.owner.calls(chat)[0]["status"] == "denied" and not remote.called and not other.called

def test_results_that_are_not_plain_text(env):
    remote = serve_mcp(token="super-secret-token"); s = connect(env, "Odd", remote)
    chat = env.owner.chat(agent(env, grant(s, "tickets.find"))["id"])
    def run(query):
        ask(env.owner, chat, s, "tickets.find", query=query)
        decide(env.owner, env.owner.calls(chat)[-1]); env.owner.run(f"/api/chats/{chat}/resume")
        c = env.owner.calls(chat)[-1]; return c["status"], c["result"]
    assert run("fail") == ("error", "No such queue")
    assert "asked for more input" in run("ask")[1]
    assert run("echo-token") == ("done", "token is [hidden]")
    assert "too large" in run("huge")[1]
    remote.shutdown(); remote.server_close()
    assert "Could not reach" in run("gone")[1]

def test_stopping_a_call_and_server_failures(env):
    remote = serve_mcp(); s = connect(env, "Slow", remote)
    chat = env.owner.chat(agent(env, grant(s, "slow"))["id"])
    ask(env.owner, chat, s, "slow"); decide(env.owner, env.owner.calls(chat)[0])
    from threading import Thread
    t = Thread(target=lambda: env.owner.run(f"/api/chats/{chat}/resume")); t.start()
    for _ in range(50):
        if remote.called: break
        time.sleep(.05)
    User(env.server, "/api/login", {"username": "owner", "password": "safe-password-1234"}).call("POST", f"/api/chats/{chat}/cancel"); t.join()
    assert env.owner.calls(chat)[0]["status"] == "cancelled" and len(remote.called) == 1
    path = f"/api/mcp-servers/{s['id']}/refresh"
    for era, message in (("broken", "did not answer like an MCP server"), ("redirect", "did not answer like an MCP server")):
        remote.era = era
        assert message in env.owner.call("POST", path, 502)["detail"]
    remote.era, remote.token = "modern", "needed"
    assert "refused access" in env.owner.call("POST", path, 502)["detail"]
    kept = next(x for x in env.owner.call("GET", "/api/mcp-servers") if x["id"] == s["id"])
    assert len(kept["tools"]) == 2 and "refused access" in kept["error"]  # A failed load keeps the known tools.

def test_administration_and_secrets(env):
    remote = serve_mcp(token="super-secret-token"); s = connect(env, "Secrets", remote)
    listed = env.owner.call("GET", "/api/mcp-servers")
    assert "super-secret-token" not in json.dumps(listed) and "/mcp" not in json.dumps([x["host"] for x in listed])
    for method, path in (("GET", ""), ("POST", ""), ("PUT", f"/{s['id']}"), ("DELETE", f"/{s['id']}"), ("POST", f"/{s['id']}/refresh")):
        env.mate.call(method, "/api/mcp-servers" + path, 403, **({"json": {"name": "xx", "url": remote.url}} if method != "GET" else {}))
    with env.db.connect() as c: raw = c.execute(sa.text("SELECT config, encrypted_secret FROM mcp_servers WHERE id=:i"), {"i": s["id"]}).one()
    assert "super-secret" not in raw[0] + raw[1] and remote.url not in raw[0] + raw[1]
    def update(status=200, **extra): return env.owner.call("PUT", f"/api/mcp-servers/{s['id']}", status, json={"name": "Secrets", **extra})
    assert update()["has_token"] and update()["tools"]
    assert not update(url=serve_mcp().url)["has_token"]  # Never sent to a new address.
    assert update(token="abcdefgh")["has_token"] and not update(clear_token=True)["has_token"]
    for bad in ({"url": "ftp://x"}, {"url": "http://user:pw@127.0.0.1/"}, {"header": "Host"}, {"header": "Mcp-Method"}, {"header": "a b"}, {"token": "a\nb"}): update(422, **bad)
    env.owner.call("POST", "/api/mcp-servers", 409, json={"name": "Secrets", "url": remote.url})
    for url in ("http://169.254.169.254/latest", "http://93.184.216.34/mcp"):
        x = env.owner.call("POST", "/api/mcp-servers", 201, json={"name": url[:30], "url": url})
        assert "llowed" in env.owner.call("POST", f"/api/mcp-servers/{x['id']}/refresh", 502)["detail"]
    env.owner.call("POST", "/api/agents", 422, json={**env.base, "mcp_tools": [{"server_id": 9999, "tool": "x", "fingerprint": "x"}]})

def test_header_rules_and_names():
    ok = {"type": "object", "properties": {"a": {"type": "object", "properties": {"b": {"type": "string", "x-mcp-header": "Deep"}}}, "x-mcp-header": {"type": "string"}}}
    assert mcp.mirrored(ok) == {"Deep": ("a", "b")}
    for bad in ({"items": {"type": "string", "x-mcp-header": "A"}}, {"properties": {"a": {"type": "string", "x-mcp-header": "bad name"}}},
                {"properties": {"a": {"type": "string", "x-mcp-header": "A"}, "b": {"type": "string", "x-mcp-header": "a"}}},
                {"anyOf": [{"properties": {"a": {"type": "string", "x-mcp-header": "A"}}}]}):
        with pytest.raises(ValueError): mcp.mirrored(bad)
    assert [mcp.encode_header(v) for v in (True, 42, "us-west1", " padded ", "=?base64?literal?=")] == ["true", "42", "us-west1", "=?base64?IHBhZGRlZCA=?=", "=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?="]
    names = {mcp.exposed(1, n) for n in ("a.b", "a_b", "a b", "x" * 128, "x" * 127)}
    assert len(names) == 5 and all(len(n) <= 60 for n in names)

def test_official_sdk_server(env):
    with socket.socket() as sock: sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(Path(__file__).parent / "sdk_server.py"), str(port)], stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try: socket.create_connection(("127.0.0.1", port), 1).close(); break
            except OSError: time.sleep(.1)
        class Remote: url, token = f"http://127.0.0.1:{port}/mcp", ""
        s = connect(env, "SDK", Remote); assert s["protocol"] == "2026-07-28"
        chat = env.owner.chat(agent(env, grant(s, "add"))["id"])
        ask(env.owner, chat, s, "add", a=2, b=40); decide(env.owner, env.owner.calls(chat)[0]); env.owner.run(f"/api/chats/{chat}/resume")
        assert env.owner.calls(chat)[0]["result"] == "42"
        # The same server also accepts the older handshake.
        with env.db.begin() as c: c.execute(sa.text("UPDATE mcp_servers SET protocol='2025-11-25' WHERE id=:i"), {"i": s["id"]})
        ask(env.owner, chat, s, "add", a=1, b=1); decide(env.owner, env.owner.calls(chat)[-1]); env.owner.run(f"/api/chats/{chat}/resume")
        assert env.owner.calls(chat)[-1]["result"] == "2"
    finally: proc.kill(); proc.wait()

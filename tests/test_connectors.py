"""Handoffs, connectors and notifications against a live server."""
import asyncio, hashlib, hmac, json, time
import pytest, sqlalchemy as sa
from app import connectors, tools
from app.tools import ToolError
from fake_model import serve
from live import Server, User
from receivers import mail, webhook

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    server, model = Server(tmp_path_factory.mktemp("conn"), MALLARDBOT_SCHEDULER_POLL="0.1", MALLARDBOT_PUBLIC_URL=""), serve()
    owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": model.url})["id"]
    class E: pass
    e = E(); e.server, e.model, e.owner = server, model, owner
    e.base = {"name": "Agent", "instructions": "Help", "provider_id": provider, "model": "m"}
    e.agent = lambda **extra: owner.call("POST", "/api/agents", 201, json={**e.base, **extra})
    e.db = sa.create_engine(server.database)
    owner.call("POST", "/api/users", 201, json={"username": "mate", "password": "member-password-1"})
    e.mate = User(server, "/api/login", {"username": "mate", "password": "member-password-1"})
    yield e
    server.kill()

def tool(name, **args): return f"TOOL {name} {json.dumps(args)}"
def until(check):
    for _ in range(150):
        if result := check(): return result
        time.sleep(.1)
    raise AssertionError("timed out")
def offered(env): return {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in env.model.seen[-1]["body"].get("tools", [])}

def test_handoff_switches_agent_with_its_own_grants(env):
    writer = env.agent(name="Writer", model="writer-model", instructions="Write well", tools=["list_files"])
    front = env.agent(name="Front desk", handoffs=[writer["id"]], tools=["write_file"])
    assert front["handoffs"] == [writer["id"]]
    chat = env.owner.chat(front["id"])
    before = len(env.model.seen)
    assert env.owner.send(chat, tool("hand_off", agent="Writer", task="Draft it", context="Keep it short"))[-1]["status"] == "completed"
    first, second = env.model.seen[before]["body"], env.model.seen[before + 1]["body"]
    assert first["model"] == "m" and second["model"] == "writer-model"
    assert second["messages"][0]["content"].startswith("Write well") and "handed you this conversation" in second["messages"][0]["content"]
    assert [t["function"]["name"] for t in second["tools"]] == ["list_files"]
    state = env.owner.read(chat)
    assert state["agent_id"] == writer["id"] and [m["agent_name"] for m in state["messages"]] == ["", "Front desk", "Writer"]
    assert "agent.handoff" in {a["action"] for a in env.owner.call("GET", "/api/audit")}
    env.owner.send(chat, "Thanks")  # A later turn stays with the writer, without the one-time note.
    assert env.model.seen[-1]["body"]["messages"][0]["content"].count("handed you") == 0

def test_handoff_is_limited_to_chosen_active_agents(env):
    other = env.agent(name="Other")
    front = env.agent(name="Gate", handoffs=[other["id"]], tools=["write_file"])
    def attempt(agent, text):
        chat = env.owner.chat(agent); env.owner.send(chat, text)
        assert env.owner.read(chat)["agent_id"] == agent
        return env.owner.calls(chat)
    assert "Choose one of: Other" in attempt(front["id"], tool("hand_off", agent="Writer", task="x"))[0]["result"]
    calls = attempt(front["id"], tool("hand_off", agent="Other", task="x") + "\n" + tool("write_file", path="a", content="b"))
    assert calls[0]["status"] == "error" and "by itself" in calls[0]["result"] and calls[1]["status"] == "pending"
    assert attempt(other["id"], tool("hand_off", agent="Gate", task="x"))[0]["status"] == "denied"
    env.owner.call("PUT", f"/api/agents/{other['id']}", json={**env.base, "name": "Other", "enabled": False})
    assert attempt(front["id"], tool("hand_off", agent="Other", task="x"))[0]["status"] == "denied"
    env.owner.call("POST", "/api/agents", 422, json={**env.base, "handoffs": [9999]})
    env.owner.call("POST", "/api/agents", 422, json={**env.base, "tools": ["hand_off"]})
    env.owner.call("DELETE", f"/api/agents/{other['id']}", 409)

def test_agents_with_the_same_name_can_be_told_apart(env):
    a, b = env.agent(name="Twin"), env.agent(name="Twin", model="twin-b")
    chat = env.owner.chat(env.agent(name="Pick", handoffs=[a["id"], b["id"]])["id"])
    env.owner.send(chat, tool("hand_off", agent=f"Twin (#{b['id']})", task="x"))
    assert env.owner.read(chat)["agent_id"] == b["id"]

def test_message_needs_grant_approval_and_a_known_connector(env):
    hook = webhook()
    c = env.owner.call("POST", "/api/connectors", 201, json={"name": "Ops hook", "kind": "webhook", "url": hook.url, "signing_secret": "shh"})
    agent = env.agent(name="Sender", tools=["send_message"])["id"]
    chat = env.owner.chat(agent)
    env.owner.send(chat, tool("send_message", connector="http://evil.test", subject="s", text="t"))
    assert "Choose one of: Ops hook" in env.owner.calls(chat)[0]["result"] and offered(env)["send_message"]["connector"]["enum"] == ["Ops hook"]
    env.owner.send(chat, tool("send_message", connector="Ops hook", subject="Report", text="All good"))
    call = env.owner.calls(chat)[-1]
    assert call["status"] == "pending" and hook.seen == []
    env.owner.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True})
    env.owner.run(f"/api/chats/{chat}/resume")
    assert env.owner.calls(chat)[-1]["result"] == "Sent to Ops hook"
    got = hook.seen[0]
    assert got["body"] == {"subject": "Report", "text": "All good", "link": ""}
    assert got["headers"]["X-MallardBot-Signature"] == "sha256=" + hmac.new(b"shh", got["raw"], hashlib.sha256).hexdigest()
    env.owner.call("PUT", f"/api/connectors/{c['id']}", json={"name": "Ops hook", "kind": "webhook", "enabled": False})
    env.owner.send(chat, "Hi"); assert "send_message" not in offered(env)

def test_connector_secrets_and_permissions(env):
    hook = webhook()
    body = {"name": "Private", "kind": "webhook", "url": hook.url}
    c = env.owner.call("POST", "/api/connectors", 201, json=body)
    env.owner.call("POST", "/api/connectors", 409, json=body)
    assert "secret-token" not in json.dumps([c, env.owner.call("GET", "/api/connectors"), env.owner.call("GET", "/api/audit")])
    with env.db.connect() as db: assert "secret-token" not in str(db.execute(sa.text("SELECT * FROM connectors")).all())
    assert "config" not in env.mate.call("GET", "/api/connectors")[0]
    for method, path in (("POST", ""), ("PUT", f"/{c['id']}"), ("DELETE", f"/{c['id']}"), ("POST", f"/{c['id']}/test")):
        env.mate.call(method, "/api/connectors" + path, 403, json=body)
    env.owner.call("PUT", f"/api/connectors/{c['id']}", json={"name": "Renamed", "kind": "webhook"})  # Keeps the saved URL.
    env.owner.call("POST", f"/api/connectors/{c['id']}/test"); assert len(hook.seen) == 1
    hook.status = 302
    env.owner.call("POST", f"/api/connectors/{c['id']}/test", 502); assert len(hook.seen) == 2  # Redirects are not followed.
    mailer = {"name": "Mail", "kind": "email", "host": "a.test", "username": "u", "password": "p", "from_addr": "a@b.test", "to_addrs": ["c@d.test"]}
    m = env.owner.call("POST", "/api/connectors", 201, json=mailer)
    env.owner.call("PUT", f"/api/connectors/{m['id']}", json={**mailer, "password": ""})
    env.owner.call("PUT", f"/api/connectors/{m['id']}", 422, json={**mailer, "password": "", "host": "evil.test"})  # A saved password stays with its server.
    for bad in ({"security": "none"}, {"to_addrs": []}, {"to_addrs": ["x@y.test\nBcc: z@y.test"]}, {"from_addr": "nope"}, {"host": ""}):
        env.owner.call("POST", "/api/connectors", 422, json={**mailer, "name": "Bad", **bad})
    env.owner.call("POST", "/api/connectors", 422, json={"name": "Bad", "kind": "slack", "url": "http://10.0.0.1/x"})

@pytest.mark.parametrize("url,ips", [("https://x.test", ["169.254.169.254"]), ("https://x.test", ["::ffff:169.254.169.254"]), ("https://x.test", ["1.1.1.1", "fe80::1"]),
    ("https://x.test", ["0.0.0.0"]), ("http://x.test", ["1.1.1.1"]), ("http://x.test", ["10.0.0.1", "1.1.1.1"])])
def test_blocked_destinations(monkeypatch, url, ips):
    async def resolve(host, port): return ips
    monkeypatch.setattr(tools, "resolve", resolve)
    with pytest.raises(ToolError): asyncio.run(connectors.target(url))

def test_chat_formats_disable_mentions():
    assert connectors.web_body("slack", "<!channel>", "a & b", "")["text"] == "&lt;!channel&gt;\na &amp; b"
    assert connectors.web_body("discord", "@everyone", "", "")["allowed_mentions"] == {"parse": []}
    with pytest.raises(ToolError): connectors.web_body("discord", "s", "x" * 2000, "")

def test_scheduled_failure_and_approval_notify_in_app_and_by_email(env):
    inbox = mail()
    c = env.owner.call("POST", "/api/connectors", 201, json={"name": "Local mail", "kind": "email", "host": "127.0.0.1", "port": inbox.port, "security": "none", "from_addr": "bot@example.test", "to_addrs": ["greg@example.test"]})
    env.owner.call("PUT", "/api/profile/notifications", json={"connector_id": c["id"]})
    assert env.owner.call("GET", "/api/state")["notify_connector_id"] == c["id"]
    agent = env.agent(name="Clerk", tools=["write_file"])["id"]
    def schedule(name, prompt):
        s = env.owner.call("POST", "/api/schedules", 201, json={"name": name, "agent_id": agent, "prompt": prompt, "every_minutes": 60})
        env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202); return s
    schedule("Fine", "Hello"); schedule("Nightly", tool("write_file", path="a.txt", content="x"))
    items = lambda: env.owner.call("GET", "/api/notifications")["items"]
    note = until(lambda: next((n for n in items() if n["delivery"] == "sent"), None))
    assert note["title"] == "Nightly: needs your approval" and note["chat_id"] and not note["read"]
    assert "Subject: Nightly: needs your approval" in inbox.seen[0] and "To: greg@example.test" in inbox.seen[0]
    time.sleep(.5); assert len(items()) == len(inbox.seen) == 1  # Said once, and nothing for the run that worked.
    broken = env.agent(name="Broken")["id"]
    agent = broken; s = env.owner.call("POST", "/api/schedules", 201, json={"name": "Doomed", "agent_id": broken, "prompt": "x", "every_minutes": 60})
    env.owner.call("PUT", f"/api/agents/{broken}", json={**env.base, "name": "Broken", "enabled": False})
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    until(lambda: any(n["title"] == "Doomed: the run failed" for n in items()))
    env.mate.call("POST", "/api/notifications/read", json={"ids": [note["id"]]})
    assert env.owner.call("GET", "/api/notifications")["unread"] == 2 and env.mate.call("GET", "/api/notifications")["items"] == []
    env.owner.call("POST", "/api/notifications/read", json={"ids": [note["id"]]})
    assert env.owner.call("GET", "/api/notifications")["unread"] == 1

def test_failed_delivery_retries_across_restart_then_stops(env):
    hook = webhook(); hook.status = 500
    c = env.owner.call("POST", "/api/connectors", 201, json={"name": "Flaky", "kind": "webhook", "url": hook.url})
    user = env.mate.call("GET", "/api/state")["user"]["id"]
    env.mate.call("PUT", "/api/profile/notifications", json={"connector_id": c["id"]})
    agent = env.agent(name="W2", tools=["write_file"])["id"]
    s = env.mate.call("POST", "/api/schedules", 201, json={"name": "Mine", "agent_id": agent, "prompt": tool("write_file", path="a", content="x"), "every_minutes": 60})
    env.mate.call("POST", f"/api/schedules/{s['id']}/run", 202)
    until(lambda: len(hook.seen) == 1)
    item = lambda: env.mate.call("GET", "/api/notifications")["items"][0]
    until(lambda: "HTTP 500" in item()["delivery_error"]); assert item()["delivery"] == "pending"
    env.server.kill(); env.server.start()
    for n in (2, 3):
        with env.db.begin() as db: db.execute(sa.text("UPDATE notifications SET next_attempt_at='2020-01-01 00:00:00' WHERE user_id=:u"), {"u": user})
        until(lambda: len(hook.seen) == n)
    until(lambda: item()["delivery"] == "failed")
    env.owner.call("DELETE", f"/api/connectors/{c['id']}")
    assert env.mate.call("GET", "/api/state")["notify_connector_id"] is None


def test_workspace_approval_does_not_follow_handoff(env):
    writer = env.agent(name="Scoped Writer", tools=["write_file"])
    front = env.agent(name="Scoped Front", handoffs=[writer["id"]], tools=["write_file"])
    o = env.owner
    chat = o.chat(front["id"])
    o.send(chat, tool("write_file", path="handoff-scope.txt", content="x"))
    call = o.calls(chat)[0]
    o.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True, "allow_workspace": True})
    o.run(f"/api/chats/{chat}/resume")
    assert o.read(chat)["workspace_auto_tools"] == ["write_file"]
    o.send(chat, tool("hand_off", agent="Scoped Writer", task="Continue"))
    assert o.read(chat)["workspace_auto_tools"] == []
    assert o.send(chat, tool("write_file", path="handoff-scope.txt", content="y"))[-1]["status"] == "awaiting_approval"
    o.call("POST", f"/api/chats/{chat}/cancel")

"""Streaming, cancellation, tool grants and approvals against a live server process."""
import json, threading, time
import pytest
from fake_model import serve
from live import Server, User

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    server, model = Server(tmp_path_factory.mktemp("live")), serve()
    owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": model.url})["id"]
    base = {"name": "Agent", "instructions": "Help", "provider_id": provider, "model": "fake-model"}
    every = [t["name"] for t in owner.call("GET", "/api/tools")]
    class E: pass
    e = E(); e.server, e.model, e.owner, e.base = server, model, owner, base
    e.plain = owner.call("POST", "/api/agents", 201, json=base)
    e.tooled = owner.call("POST", "/api/agents", 201, json={**base, "name": "Tooled", "tools": every})
    yield e
    server.kill()

def tool(name, **args): return f"TOOL {name} {json.dumps(args)}"

def wait_text(user, chat, run):
    """Start a slow run in the background and return once it is streaming."""
    seen, out = threading.Event(), []
    def go():
        with user.http.stream("POST", f"/api/chats/{chat}/{run}", json={"content": "SLOW"}) as r:
            for line in r.iter_lines():
                out.append(json.loads(line)); seen.set()
    t = threading.Thread(target=go); t.start(); assert seen.wait(10)
    return t, out

def test_stream_increments_and_json_fallback(env):
    chat = env.owner.chat(env.plain["id"])
    events = env.owner.send(chat, "Hi")
    deltas = [e["text"] for e in events if e["type"] == "delta"]
    assert len(deltas) > 2 and "".join(deltas) == "Confirmed local model response"
    assert events[-1] == {"type": "end", "status": "completed", "error": ""}
    env.owner.send(chat, "JSON")
    assert env.owner.read(chat)["messages"][-1]["content"] == "Plain JSON answer"

def test_errors_retry_and_regenerate(env):
    chat = env.owner.chat(env.plain["id"])
    assert env.owner.send(chat, "FAIL")[-1]["status"] == "error"
    state = env.owner.read(chat)
    assert "HTTP 500" in state["run"]["error"] and [m["role"] for m in state["messages"]] == ["user"]
    assert env.owner.send(chat, "FLAKY")[-1]["status"] == "completed"
    before = env.owner.read(chat)["messages"]
    assert env.owner.run(f"/api/chats/{chat}/retry")[-1]["status"] == "completed"
    assert [m["role"] for m in env.owner.read(chat)["messages"]] == [m["role"] for m in before]

def test_cancel_keeps_partial_and_blocks_parallel_runs(env):
    chat = env.owner.chat(env.plain["id"])
    thread, out = wait_text(env.owner, chat, "stream")
    env.owner.call("POST", f"/api/chats/{chat}/stream", 409, json={"content": "second"})
    env.owner.call("POST", f"/api/chats/{chat}/cancel")
    thread.join(5); assert out[-1]["status"] == "cancelled"
    state = env.owner.read(chat)
    assert state["run"]["status"] == "cancelled" and state["messages"][-1]["content"].startswith("tick0")
    assert len(state["messages"]) == 2
    env.owner.call("POST", f"/api/chats/{chat}/cancel", 409)

def test_disconnect_does_not_lose_run_and_delete_stops_it(env):
    chat = env.owner.chat(env.plain["id"])
    with env.owner.http.stream("POST", f"/api/chats/{chat}/stream", json={"content": "SLOW"}) as r: next(r.iter_lines())
    time.sleep(.5); assert env.owner.read(chat)["run"]["status"] == "running"
    env.owner.call("DELETE", f"/api/chats/{chat}")
    env.owner.call("GET", f"/api/chats/{chat}", 404)

def test_tools_are_denied_by_default(env):
    assert env.plain["tools"] == []
    chat = env.owner.chat(env.plain["id"])
    assert env.owner.send(chat, tool("list_files"))[-1]["status"] == "completed"
    assert env.owner.calls(chat)[0]["status"] == "denied"
    chat = env.owner.chat(env.tooled["id"])
    env.owner.send(chat, tool("shell", cmd="id") + "\n" + tool("read_file", path="../../encryption.key") + "\n" + tool("read_file", nope=1))
    assert [c["status"] for c in env.owner.calls(chat)] == ["denied", "error", "error"]
    env.owner.call("POST", "/api/agents", 422, json={**env.base, "tools": ["shell"]})

def test_write_waits_for_approval_then_runs_once(env):
    o, chat = env.owner, env.owner.chat(env.tooled["id"])
    assert o.send(chat, tool("write_file", path="notes/a.txt", content="hello duck"))[-1]["status"] == "awaiting_approval"
    call = o.calls(chat)[0]
    assert call["status"] == "pending" and call["arguments"]["content"] == "hello duck" and o.call("GET", "/api/files") == []
    o.call("POST", f"/api/chats/{chat}/resume", 409)
    o.call("POST", f"/api/chats/{chat}/stream", 409, json={"content": "skip it"})
    assert o.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True}) == {"remaining": 0}
    o.call("POST", f"/api/tool-calls/{call['id']}/decision", 409, json={"approve": True})
    assert o.run(f"/api/chats/{chat}/resume")[-1]["status"] == "completed"
    o.call("POST", f"/api/chats/{chat}/resume", 409)
    assert o.http.get("/api/files/content", params={"path": "notes/a.txt"}).text == "hello duck"
    assert "Saved notes/a.txt" in o.read(chat)["messages"][-1]["content"]
    o.send(chat, tool("read_file", path="notes/a.txt"))
    assert "hello duck" in o.read(chat)["messages"][-1]["content"]
    o.send(chat, tool("write_file", path="notes/a.txt", content="x"))
    assert "replaces" in o.calls(chat)[-1]["note"]
    o.call("POST", f"/api/chats/{chat}/cancel")
    assert o.calls(chat)[-1]["status"] == "cancelled"
    actions = {a["action"] for a in o.call("GET", "/api/audit")}
    assert {"tool.requested", "tool.approved", "tool.done", "run.cancelled"} <= actions
    assert "hello duck" not in json.dumps(o.call("GET", "/api/audit"))

def test_deny_and_blocked_fetch(env):
    o, chat = env.owner, env.owner.chat(env.tooled["id"])
    o.send(chat, tool("write_file", path="no.txt", content="x") + "\n" + tool("fetch_url", url=env.model.url.replace("127.0.0.1", "localhost")) + "\n" + tool("fetch_url", url="http://127.0.0.1/"))
    first, *rest = o.calls(chat)
    assert o.call("POST", f"/api/tool-calls/{first['id']}/decision", json={"approve": False})["remaining"] == 2
    for c in rest: o.call("POST", f"/api/tool-calls/{c['id']}/decision", json={"approve": True})
    o.run(f"/api/chats/{chat}/resume")
    assert [c["status"] for c in o.calls(chat)] == ["denied", "error", "error"]
    assert "not on the public internet" in o.calls(chat)[2]["result"]
    assert all(f["path"] != "no.txt" for f in o.call("GET", "/api/files"))

def test_revoked_grant_blocks_approved_call(env):
    o, chat = env.owner, env.owner.chat(env.tooled["id"])
    o.send(chat, tool("write_file", path="late.txt", content="x"))
    call = o.calls(chat)[0]
    o.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True})
    body = {**env.base, "name": "Tooled"}
    assert o.call("PUT", f"/api/agents/{env.tooled['id']}", json=body)["tools"] == env.tooled["tools"]
    o.call("PUT", f"/api/agents/{env.tooled['id']}", json={**body, "tools": []})
    o.run(f"/api/chats/{chat}/resume")
    o.call("PUT", f"/api/agents/{env.tooled['id']}", json={**body, "tools": env.tooled["tools"]})
    assert o.calls(chat)[0]["status"] == "denied"

def test_users_are_isolated(env):
    env.owner.call("PUT", "/api/files", json={"path": "private.txt", "content": "owner only"})
    env.owner.call("POST", "/api/users", 201, json={"username": "mate", "password": "member-password-1"})
    mate = User(env.server, "/api/login", {"username": "mate", "password": "member-password-1"})
    chat = env.owner.chat(env.tooled["id"])
    env.owner.send(chat, tool("write_file", path="b.txt", content="x"))
    call = env.owner.calls(chat)[0]["id"]
    mate.call("POST", f"/api/tool-calls/{call}/decision", 404, json={"approve": True})
    for action in ("cancel", "resume", "retry"): mate.call("POST", f"/api/chats/{chat}/{action}", 404)
    assert mate.call("GET", "/api/files") == []
    assert mate.http.get("/api/files/content", params={"path": "private.txt"}).status_code == 422
    env.owner.call("POST", f"/api/chats/{chat}/cancel")

def test_restart_recovers_runs_and_keeps_approvals(env):
    o = env.owner
    paused, busy = o.chat(env.tooled["id"]), o.chat(env.plain["id"])
    o.send(paused, tool("write_file", path="after.txt", content="survived"))
    with o.http.stream("POST", f"/api/chats/{busy}/stream", json={"content": "SLOW"}) as r: next(r.iter_lines())
    env.server.kill(); env.server.start()
    assert o.read(busy)["run"]["status"] == "interrupted"
    call = o.calls(paused)[0]; assert call["status"] == "pending"
    o.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True})
    assert o.run(f"/api/chats/{paused}/resume")[-1]["status"] == "completed"
    assert o.http.get("/api/files/content", params={"path": "after.txt"}).text == "survived"

def test_git_clone_permission_and_approval(env):
    o = env.owner
    chat = o.chat(env.plain["id"])
    o.send(chat, tool("git_clone", url="https://github.com/octocat/Hello-World"))
    assert o.calls(chat)[0]["status"] == "denied"
    chat = o.chat(env.tooled["id"])
    assert o.send(chat, tool("git_clone", url="https://github.com/octocat/Hello-World"))[-1]["status"] == "awaiting_approval"
    call = o.calls(chat)[0]
    assert call["status"] == "pending"
    assert "No code is run" in call["note"]
    o.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": False})
    o.run(f"/api/chats/{chat}/resume")
    assert o.calls(chat)[0]["status"] == "denied"
    assert o.send(chat, tool("git_clone", url="file:///tmp/private"))[-1]["status"] == "awaiting_approval"
    call = o.calls(chat)[-1]
    o.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True})
    o.run(f"/api/chats/{chat}/resume")
    assert o.calls(chat)[-1]["status"] == "error"


def test_allow_workspace_scope_and_revoke(env):
    o = env.owner
    chat = o.chat(env.tooled["id"])
    other = o.chat(env.tooled["id"])
    o.call("PUT", "/api/files", json={"path": "scope.txt", "content": "old line\n"})
    prompt = "\n".join([tool("write_file", path="scope.txt", content="new line\n"),
        tool("write_file", path="scope-new.txt", content="more"),
        tool("fetch_url", url="http://127.0.0.1/"),
        tool("git_remove", path="repositories/example/repo")])
    assert o.send(chat, prompt)[-1]["status"] == "awaiting_approval"
    first, second, fetch, remove = o.calls(chat)
    assert "replaces" in first["note"] and "-old line" in first["preview"] and "+new line" in first["preview"]
    assert "Creates a new file" in second["note"]
    assert not fetch["can_allow_workspace"] and not remove["can_allow_workspace"]
    o.call("POST", f"/api/tool-calls/{fetch['id']}/decision", 422, json={"approve": True, "allow_workspace": True})
    assert o.call("POST", f"/api/tool-calls/{first['id']}/decision", json={"approve": True, "allow_workspace": True}) == {"remaining": 2}
    assert [c["status"] for c in o.calls(chat)] == ["approved", "approved", "pending", "pending"]
    for c in (fetch, remove):
        o.call("POST", f"/api/tool-calls/{c['id']}/decision", json={"approve": False})
    assert o.run(f"/api/chats/{chat}/resume")[-1]["status"] == "completed"
    assert set(o.read(chat)["workspace_auto_tools"]) == {"git_clone", "write_file"}
    assert not o.read(other)["workspace_auto_tools"]
    assert o.send(chat, tool("read_file", path="scope.txt"))[-1]["status"] == "completed"
    assert "new line" in o.calls(chat)[-1]["result"]
    assert o.send(chat, tool("write_file", path="scope-next.txt", content="next"))[-1]["status"] == "completed"
    assert o.calls(chat)[-1]["scope_approved"]
    assert o.send(other, tool("write_file", path="scope-other.txt", content="other"))[-1]["status"] == "awaiting_approval"
    assert o.calls(other)[-1]["status"] == "pending"
    o.call("POST", f"/api/chats/{other}/cancel")
    o.call("POST", f"/api/chats/{chat}/workspace-approval/revoke")
    assert not o.read(chat)["workspace_auto_tools"]
    assert o.send(chat, tool("write_file", path="scope-next.txt", content="different"))[-1]["status"] == "awaiting_approval"
    o.call("POST", f"/api/chats/{chat}/cancel")
    assert {"chat.workspace_allowed", "tool.scope_approved", "chat.workspace_revoked"} <= {a["action"] for a in o.call("GET", "/api/audit")}

def test_revoke_during_mixed_approval(env):
    o = env.owner
    chat = o.chat(env.tooled["id"])
    o.send(chat, tool("write_file", path="revoked-scope.txt", content="x") + "\n" + tool("fetch_url", url="http://127.0.0.1/"))
    write, fetch = o.calls(chat)
    o.call("POST", f"/api/tool-calls/{write['id']}/decision", json={"approve": True, "allow_workspace": True})
    o.call("POST", f"/api/chats/{chat}/workspace-approval/revoke")
    assert [c["status"] for c in o.calls(chat)] == ["pending", "pending"]
    o.call("POST", f"/api/chats/{chat}/cancel")
    assert not any(f["path"] == "revoked-scope.txt" for f in o.call("GET", "/api/files"))

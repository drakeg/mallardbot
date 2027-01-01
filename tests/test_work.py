"""Work items are shared between one person's agents and conversations, and with nobody else."""
import json
import pytest
from fake_model import serve
from live import Server, User

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    server = Server(tmp_path_factory.mktemp("work")); owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": serve().url})["id"]
    agents = [owner.call("POST", "/api/agents", 201, json={"name": n, "instructions": "x", "provider_id": provider, "model": "m", "tools": t})["id"] for n, t in (("Scout", ["work_list", "work_read", "work_add", "work_update"]), ("Builder", ["work_list", "work_read", "work_update"]), ("None", []))]
    owner.call("POST", "/api/users", 201, json={"username": "other", "password": "safe-password-1234"})
    yield type("Env", (), dict(server=server, owner=owner, agents=agents, other=User(server, "/api/login", {"username": "other", "password": "safe-password-1234"})))
    server.kill()

def ask(user, agent_id, name, /, **args):
    chat = user.chat(agent_id); user.send(chat, f"TOOL {name} {json.dumps(args)}"); call = user.calls(chat)[-1]; return chat, call["status"], call["result"]

def test_items_carry_over_between_agents_and_conversations(env):
    scout, builder, none = env.agents
    chat, status, text = ask(env.owner, scout, "work_add", title="Fix the dock", details="Loose board", agent="builder"); assert status == "done" and "(for Builder)" in text
    item = env.owner.call("GET", "/api/work")[0]; assert (item["title"], item["status"], item["agent_id"]) == ("Fix the dock", "open", builder)
    assert "Fix the dock" in ask(env.owner, builder, "work_list")[2]
    chat2, _, _ = ask(env.owner, builder, "work_update", id=item["id"], note="Board replaced", status="done")
    text = ask(env.owner, scout, "work_read", id=item["id"])[2]; assert "[done]" in text and "Builder: Board replaced" in text and "Loose board" in text
    assert ask(env.owner, scout, "work_list")[2] == "No matching work items." and "Fix the dock" in ask(env.owner, scout, "work_list", status="done")[2]
    notes = env.owner.call("GET", f"/api/work/{item['id']}")["notes"]; assert [(n["agent_name"], n["chat_id"]) for n in notes] == [("Scout", chat), ("Builder", chat2)]
    env.owner.call("DELETE", f"/api/chats/{chat}"); assert env.owner.call("GET", f"/api/work/{item['id']}")["notes"][0]["chat_id"] is None
    assert ask(env.owner, none, "work_list")[1] == "denied" and ask(env.owner, scout, "work_add", title="x", agent="Nobody")[1] == "error" and ask(env.owner, scout, "work_update", id=item["id"], note="x", status="lost")[1] == "error"
    assert any(a["action"] == "work.updated" for a in env.owner.call("GET", "/api/audit"))

def test_nobody_else_sees_them(env):
    item = env.owner.call("POST", "/api/work", 201, json={"title": "Private plan"})["id"]
    assert env.other.call("GET", "/api/work") == [] and "no work item" in ask(env.other, env.agents[0], "work_read", id=item)[2] and "no work item" in ask(env.other, env.agents[0], "work_update", id=item, note="hi")[2]
    env.other.call("GET", f"/api/work/{item}", 404); env.other.call("DELETE", f"/api/work/{item}", 404)
    env.other.call("PUT", f"/api/work/{item}", 404, json={"title": "x", "version": 1}); env.other.call("POST", f"/api/work/{item}/notes", 404, json={"content": "x"})

def test_editing(env):
    item = env.owner.call("POST", "/api/work", 201, json={"title": "Plan", "agent_id": env.agents[0]}); path = f"/api/work/{item['id']}"
    ask(env.owner, env.agents[0], "work_update", id=item["id"], note="Agent was here", status="in_progress")
    env.owner.call("PUT", path, 409, json={"title": "Plan B", "version": item["version"]})
    now = env.owner.call("GET", path); saved = env.owner.call("PUT", path, json={"title": "Plan B", "status": "blocked", "version": now["version"]}); assert saved["status"] == "blocked" and saved["agent_id"] is None
    assert env.owner.call("POST", path + "/notes", 201, json={"content": " Waiting "})["notes"][-1]["content"] == "Waiting"
    for bad in ({"title": " "}, {"title": "x", "status": "lost"}, {"title": "x", "agent_id": 9999}): env.owner.call("POST", "/api/work", 422, json=bad)
    env.owner.call("DELETE", path); env.owner.call("GET", path, 404)

def test_sharing(env):
    scout = env.agents[0]; other = env.owner.call("GET", "/api/people")[0]["id"]
    chat, _, _ = ask(env.owner, scout, "work_add", title="Paint the boat"); item = env.owner.call("GET", "/api/work")[0]; path = f"/api/work/{item['id']}"; shares = path + "/shares"
    assert not item["shared"]; private = env.owner.call("POST", "/api/work", 201, json={"title": "Secret"})["id"]
    for bad in ({"user_id": 1, "role": "edit"}, {"user_id": 99, "role": "edit"}, {"user_id": other, "role": "owner"}): env.owner.call("PUT", shares, 422, json=bad)
    env.owner.call("PUT", shares, json={"user_id": other, "role": "view"})
    assert [i["id"] for i in env.other.call("GET", "/api/work")] == [item["id"]] and "shared work item" in env.other.call("GET", "/api/notifications")["items"][0]["title"]
    seen = env.other.call("GET", path); assert (seen["role"], seen["owner"]) == ("view", "owner") and seen["notes"][0]["chat_id"] is None and env.owner.call("GET", path)["notes"][0]["chat_id"] == chat
    for method, where, body in (("PUT", path, {"title": "x", "version": seen["version"]}), ("POST", path + "/notes", {"content": "x"}), ("PUT", shares, {"user_id": other, "role": "edit"}), ("DELETE", path, None), ("DELETE", shares + "/1", None)): env.other.call(method, where, 403, json=body)
    assert "viewing only" in ask(env.other, scout, "work_update", id=item["id"], note="x")[2]
    assert "shared by owner" in ask(env.other, scout, "work_list")[2] and "Secret" not in ask(env.other, scout, "work_list")[2]; env.other.call("GET", f"/api/work/{private}", 404)
    env.owner.call("PUT", shares, json={"user_id": other, "role": "edit"}); now = env.other.call("GET", path)
    assert env.other.call("PUT", path, json={"title": "Paint the blue boat", "version": now["version"]})["title"] == "Paint the blue boat"
    assert env.other.call("POST", path + "/notes", 201, json={"content": "Got paint"})["notes"][-1]["author"] == "other"; assert "other: Got paint" in ask(env.owner, scout, "work_read", id=item["id"])[2]
    env.other.call("DELETE", shares + f"/{other}"); env.other.call("GET", path, 404); assert env.other.call("GET", "/api/work") == []

def test_agents_ask_before_changing_shared_items(env):
    scout = env.agents[0]; other = env.owner.call("GET", "/api/people")[0]["id"]; item = env.owner.call("POST", "/api/work", 201, json={"title": "Dredge"})["id"]; shares = f"/api/work/{item}/shares"
    assert ask(env.owner, scout, "work_update", id=item, note="private so far")[1] == "done"
    env.owner.call("PUT", shares, json={"user_id": other, "role": "edit"})
    def decide(user, chat, approve):
        call = user.calls(chat)[-1]; assert call["status"] == "pending" and not call["can_allow_workspace"]; user.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": approve}); user.run(f"/api/chats/{chat}/resume"); return user.calls(chat)[-1]
    def notes(): return [n["content"] for n in env.owner.call("GET", f"/api/work/{item}")["notes"]]
    chat, _, _ = ask(env.owner, scout, "work_update", id=item, note="denied note"); assert "Seen by: you, other" in env.owner.calls(chat)[-1]["preview"]; decide(env.owner, chat, False); assert "denied note" not in notes()
    chat, _, _ = ask(env.other, scout, "work_update", id=item, note="from other", status="done"); assert "open → done" in env.other.calls(chat)[-1]["preview"]; assert decide(env.other, chat, True)["status"] == "done" and "from other" in notes()
    assert "Scout (for other): from other" in ask(env.owner, scout, "work_read", id=item)[2]
    chat, _, _ = ask(env.other, scout, "work_update", id=item, note="too late"); env.owner.call("DELETE", f"{shares}/{other}"); assert decide(env.other, chat, True)["status"] == "error" and "too late" not in notes()
    env.owner.call("PUT", shares, json={"user_id": other, "role": "edit"}); chat, _, _ = ask(env.owner, scout, "work_update", id=item, note="stale"); env.owner.call("PUT", shares, json={"user_id": other, "role": "view"}); assert "Nothing was changed" in decide(env.owner, chat, True)["result"] and "stale" not in notes()

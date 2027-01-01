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

"""Provider readiness checks, clear failure messages, and memory that agents propose."""
import json
import pytest
from fake_model import serve
from live import Server, User

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    server, model = Server(tmp_path_factory.mktemp("health"), MALLARDBOT_MODEL_TIMEOUT="1"), serve()
    owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": model.url})["id"]
    agent = owner.call("POST", "/api/agents", 201, json={"name": "Agent", "instructions": "Help", "provider_id": provider, "model": "fake-model", "tools": ["remember"]})["id"]
    owner.call("POST", "/api/users", 201, json={"username": "mate", "password": "member-password-1"})
    class E: pass
    e = E(); e.model, e.owner, e.provider, e.agent = model, owner, provider, agent
    e.mate = User(server, "/api/login", {"username": "mate", "password": "member-password-1"})
    yield e
    server.kill()

@pytest.fixture(autouse=True)
def reset(env):
    lists = dict(env.model.lists); yield
    env.model.mode, env.model.lists = "", lists

def check(env, model=""): return {s["name"]: (s["status"], s["detail"]) for s in env.owner.call("POST", f"/api/providers/{env.provider}/check", json={"model": model})["steps"]}

def test_ready_provider(env):
    assert [s for s, _ in check(env).values()] == ["ok"] * 4
    assert check(env, "typo")["Model list"][0] == "warn"
    env.mate.call("POST", f"/api/providers/{env.provider}/check", 403, json={})
    empty = env.owner.call("POST", "/api/providers", 201, json={"name": "Unused", "base_url": env.model.url})["id"]
    assert [s["status"] for s in env.owner.call("POST", f"/api/providers/{empty}/check", json={})["steps"]] == ["ok", "skip"]

@pytest.mark.parametrize("mode, step, status, text", [
    ("no_temperature", "Chat", "warn", "temperature"), ("no_stream", "Chat", "warn", "does not stream"), ("reasoning", "Chat", "warn", "reasoning"),
    ("no_tools", "Tool calling", "fail", "may not support tools"), ("text_tools", "Tool calling", "warn", "plain text"), ("stall", "Chat", "fail", "sent nothing for 1 seconds")])
def test_quirks_are_named(env, mode, step, status, text):
    env.model.mode = mode
    found = check(env)[step]
    assert found[0] == status and text in found[1]

@pytest.mark.parametrize("lists, models, note", [
    ({"/v1/models": (200, [{"id": "bare"}])}, ["bare"], ""), ({"/v1/models": (200, {"models": [{"name": "n"}, "s"]})}, ["n", "s"], ""),
    ({"/api/tags": (200, {"models": [{"name": "llama3.2:latest"}]})}, ["llama3.2:latest"], "Ollama")])
def test_model_list_shapes(env, lists, models, note):
    env.model.lists = lists
    r = env.owner.call("GET", f"/api/providers/{env.provider}/models")
    assert r["models"] == models and note in r.get("note", "")

def test_base_url_without_v1_is_explained(env):
    p = env.owner.call("POST", "/api/providers", 201, json={"name": "Short", "base_url": env.model.url.removesuffix("/v1")})["id"]
    r = env.owner.call("GET", f"/api/providers/{p}/models")
    assert r["models"] == ["fake-model"] and env.model.url in r["note"]

def test_chat_failures_say_what_to_do(env):
    chat = env.owner.chat(env.agent)
    def fail(mode):
        env.model.mode = mode; before = len(env.model.seen)
        end = env.owner.send(chat, "Hello")[-1]; assert end["status"] == "error"
        return end["error"], len(env.model.seen) - before
    error, tries = fail("context"); assert "too long for the model" in error and "SECRET-DETAIL" not in error and tries == 1
    error, tries = fail("stall"); assert "loading a large model" in error and tries == 1  # A slow server is not asked again.
    env.model.mode = "no_temperature"
    assert env.owner.send(chat, "Hello")[-1]["status"] == "completed"
    env.model.mode, env.model.flaked = "", False
    events = env.owner.send(chat, "FLAKY")
    assert events[0]["type"] == "notice" and "busy (HTTP 503). Trying again in 1 second" in events[0]["text"] and events[-1]["status"] == "completed"
    p = env.owner.call("POST", "/api/providers", 201, json={"name": "Down", "base_url": "http://127.0.0.1:1/v1"})["id"]
    a = env.owner.call("POST", "/api/agents", 201, json={"name": "Down", "instructions": "x", "provider_id": p, "model": "m"})["id"]
    assert "Could not connect" in env.owner.send(env.owner.chat(a), "Hi")[-1]["error"]

def test_agent_proposes_memory_and_user_controls_it(env):
    path = f"/api/agents/{env.agent}/memory"; chat = env.owner.chat(env.agent)
    def remember(note, approve=True):
        env.owner.send(chat, "TOOL remember " + json.dumps({"note": note})); call = env.owner.calls(chat)[-1]
        assert call["status"] == "pending" and not call["can_allow_workspace"]
        env.owner.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": approve}); env.owner.run(f"/api/chats/{chat}/resume")
        return env.owner.calls(chat)[-1]
    remember("No thanks", approve=False); assert env.owner.call("GET", path)["content"] == ""
    assert remember("Uses\nmetric units")["status"] == "done"
    remember("Uses metric units"); remember("Lives by a lake")
    saved = env.owner.call("GET", path)["content"]; assert saved == "- Uses metric units\n- Lives by a lake"
    assert env.mate.call("GET", path)["content"] == "" and env.mate.call("GET", "/api/state")["memory_agent_ids"] == []
    assert env.owner.call("GET", "/api/state")["memory_agent_ids"] == [env.agent]
    env.owner.send(chat, "Hello"); assert "Lives by a lake" in env.model.seen[-1]["body"]["messages"][0]["content"]
    env.owner.call("PUT", path, 409, json={"content": "stale", "previous": "- Uses metric units"})
    env.owner.call("PUT", path, json={"content": "x" * 7990, "previous": saved})
    assert "full" in remember("More than fits")["result"]
    env.owner.call("DELETE", path); env.owner.call("DELETE", path, 404)
    assert env.owner.call("GET", path)["content"] == ""

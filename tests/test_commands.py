"""Allowlisted commands: what may run, approval, limits, live output, stop and the log. The runner is a real process here,
without the container around it; scripts/docker_smoke.sh checks the isolation."""
import json, sys, threading, time
from pathlib import Path
import pytest
from app import commands, tools
from app.tools import ToolError
from fake_model import serve
from live import Server, User
from local_runner import Runner

REPO = "repositories/duck/pond"
PYTHON = Path(sys.executable).name

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    runner = Runner(); server = Server(tmp_path_factory.mktemp("commands"), MALLARDBOT_RUNNER_SOCKET=runner.socket)
    owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": serve().url})["id"]
    agent = owner.call("POST", "/api/agents", 201, json={"name": "Runner", "instructions": "x", "provider_id": provider, "model": "m", "tools": ["run_command", "current_time"]})["id"]
    owner.call("POST", "/api/users", 201, json={"username": "other", "password": "safe-password-1234"})
    repo = server.data / "workspaces/1" / REPO; (repo / ".git").mkdir(parents=True); (repo / ".git/config").write_text("private"); (repo / "sub").mkdir()
    (repo / "hello.py").write_text("import os\nprint(sorted(os.listdir('.')), 'SECRET_IN_RUNNER' in os.environ)\nopen('made.txt', 'w').write('x')\n")
    (repo / "slow.py").write_text("import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\nfor i in range(300):\n    print('tick', i, '\\U0001f986', flush=True); time.sleep(.1)\n")
    (repo / "noisy.py").write_text("print('start'); print('x' * 400_000); print('end')\n"); (repo / "fail.py").write_text("raise SystemExit(3)\n")
    (repo / "outside").symlink_to("/etc")
    yield type("Env", (), dict(server=server, runner=runner, owner=owner, agent=agent, repo=repo, other=User(server, "/api/login", {"username": "other", "password": "safe-password-1234"})))
    server.kill(); runner.close()

def settings(env, enabled=True, allowed=(PYTHON,), timeout=20): return env.owner.call("PUT", "/api/commands", json={"enabled": enabled, "allowed": list(allowed), "timeout": timeout})

def ask(env, command, path=REPO):
    chat = env.owner.chat(env.agent); env.owner.send(chat, f"TOOL run_command {json.dumps({'command': command, 'path': path})}"); return chat, env.owner.calls(chat)[-1]

def approve(env, chat, call):
    env.owner.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True}); return env.owner.run(f"/api/chats/{chat}/resume")

def background(env, chat, call):
    env.owner.call("POST", f"/api/tool-calls/{call['id']}/decision", json={"approve": True}); seen, out = threading.Event(), []
    def go():
        with env.owner.http.stream("POST", f"/api/chats/{chat}/resume") as r:
            for line in r.iter_lines():
                out.append(json.loads(line))
                if out[-1]["type"] == "progress" and "tick 3" in out[-1]["text"]: seen.set()
    thread = threading.Thread(target=go); thread.start(); assert seen.wait(15); return thread, out

@pytest.mark.parametrize("command", ["pytest | cat", "pytest && rm x", "pytest;ls", "pytest > out", "pytest 2>&1", "./pytest", "/bin/ls", "X=1 pytest", "$(ls)", "", "  ", "pytest 'x", "pytest\nls", "-c"])
def test_refused_syntax(command):
    with pytest.raises(ToolError): commands.split(command)

def test_allowlist_matches_whole_words():
    assert commands.split("pytest -k 'a < b' tests") == ["pytest", "-k", "a < b", "tests"]
    entries = commands.clean_allowed([" python  -m pytest ", "", "make test", "python -m pytest"]); assert entries == ["python -m pytest", "make test"]
    for command, ok in (("python -m pytest -q", True), ("python -m pip", False), ("python", False), ("make tests", False), ("make test x", True)): assert commands.allowed(commands.split(command), entries) is ok

def test_output_is_tidied():
    assert commands.tidy("\x1b[31mred\x1b[0m\r\n 5%\r 10%\rdone\n\x07ok") == "red\ndone\nok"
    long = commands.shorten("a" * 9000 + "b" * 30_000); assert len(long) < tools.MAX_RESULT_CHARS - 1500 and long.endswith("b") and "left out" in long

def test_off_by_default_and_settings(env):
    found = env.owner.call("GET", "/api/commands"); assert (found["enabled"], found["allowed"], found["available"]) == (False, [], True)
    chat, call = ask(env, f"{PYTHON} hello.py"); assert call["status"] == "denied" and "not granted" in call["result"]
    env.other.call("GET", "/api/commands", 403); env.other.call("PUT", "/api/commands", 403, json={"enabled": True, "allowed": ["ls"], "timeout": 10})
    for bad in ({"allowed": []}, {"allowed": ["a | b"]}, {"allowed": ["ls"], "timeout": 1}): env.owner.call("PUT", "/api/commands", 422, json={"enabled": True, "timeout": 10, **bad})

def test_runs_a_copy_after_approval(env):
    settings(env); chat, call = ask(env, f"{PYTHON} hello.py")
    assert call["status"] == "pending" and not call["can_allow_workspace"] and "Network: none" in call["preview"] and f"{PYTHON} hello.py" in call["preview"]
    approve(env, chat, call); call = env.owner.calls(chat)[-1]
    assert call["status"] == "done" and "Exit code 0" in call["result"] and "made.txt" in call["result"] and ".git" not in call["result"] and "outside" not in call["result"] and "] False" in call["result"]
    assert not (env.repo / "made.txt").exists() and not any(env.runner.work.iterdir())
    log = env.owner.call("GET", "/api/commands")["runs"][0]; assert (log["username"], log["agent_name"], log["command"], log["path"], log["status"], log["exit_code"]) == ("owner", "Runner", f"{PYTHON} hello.py", REPO, "finished", 0)
    actions = [a["action"] for a in env.owner.call("GET", "/api/audit")]; assert {"tool.requested", "tool.approved", "tool.done", "commands.settings"} <= set(actions)

def test_exit_code_unknown_program_and_large_output(env):
    settings(env, allowed=(PYTHON, "no-such-program"))
    for command, text in ((f"{PYTHON} fail.py", "Exit code 3"), ("no-such-program", "not installed"), (f"{PYTHON} noisy.py", "were not kept")):
        chat, call = ask(env, command); approve(env, chat, call); assert text in env.owner.calls(chat)[-1]["result"]

def test_refused_before_asking(env):
    settings(env)
    for command, path, text in (("rm -rf .", REPO, "not on the administrator"), (f"{PYTHON} a | b", REPO, "one command"), (f"{PYTHON} x", "repositories/duck/none", "not found"), (f"{PYTHON} x", "../2", "exact")):
        _, call = ask(env, command, path); assert call["status"] == "error" and text in call["result"]

def test_changes_after_asking_stop_it(env):
    settings(env)
    chat, call = ask(env, f"{PYTHON} hello.py"); (env.repo / "sub/new.txt").write_text("x"); approve(env, chat, call); assert "changed after you were asked" in env.owner.calls(chat)[-1]["result"]
    chat, call = ask(env, f"{PYTHON} hello.py"); settings(env, allowed=("make",)); approve(env, chat, call); assert env.owner.calls(chat)[-1]["status"] == "error"
    settings(env); chat, call = ask(env, f"{PYTHON} hello.py"); settings(env, enabled=False); approve(env, chat, call); assert env.owner.calls(chat)[-1]["status"] == "denied"

def test_repository_rule_blocks(env):
    settings(env); path = "/api/repositories/duck/pond/rules"
    env.owner.call("PUT", path, 422, json={"rules": {"command": "allow"}}); env.owner.call("PUT", path, json={"rules": {"command": "block"}})
    assert ask(env, f"{PYTHON} hello.py")[1]["status"] == "denied"; env.owner.call("PUT", path, json={"rules": {"command": "ask"}})

def test_live_output_then_stop_only_the_command(env):
    settings(env); chat, call = ask(env, f"{PYTHON} slow.py"); thread, out = background(env, chat, call)
    now = env.owner.calls(chat)[-1]; assert now["status"] == "executing" and "tick 1" in now["progress"]
    env.other.call("POST", f"/api/tool-calls/{call['id']}/stop", 404); env.owner.call("POST", f"/api/tool-calls/{call['id']}/stop"); thread.join(10)
    text = ""
    for e in out:
        if e["type"] == "progress": assert e["at"] == len(text.encode("utf-16-le")) // 2; text += e["text"]
    first = env.owner.calls(chat)[0]; assert first["status"] == "cancelled" and "Stopped by the user" in first["result"] and "tick 3" in first["result"]
    assert out[-1]["status"] == "completed" and "RESULTS: Stopped" in env.owner.read(chat)["messages"][-1]["content"]
    assert env.owner.call("GET", "/api/commands")["runs"][0]["status"] == "stopped"; env.owner.call("POST", f"/api/tool-calls/{call['id']}/stop", 409)

def test_stopping_the_answer_and_time_limit(env):
    settings(env); chat, call = ask(env, f"{PYTHON} slow.py"); thread, out = background(env, chat, call)
    env.owner.call("POST", f"/api/chats/{chat}/cancel"); thread.join(10); first = env.owner.calls(chat)[0]
    assert out[-1]["status"] == "cancelled" and first["status"] == "cancelled" and "tick 3" in first["result"]
    settings(env, timeout=5); chat, call = ask(env, f"{PYTHON} slow.py"); began = time.time(); approve(env, chat, call)
    assert time.time() - began < 15 and "time limit of 5" in env.owner.calls(chat)[-1]["result"] and env.owner.call("GET", "/api/commands")["runs"][0]["status"] == "timeout"

def test_one_at_a_time(env):
    settings(env); (c1, a), (c2, b) = ask(env, f"{PYTHON} slow.py"), ask(env, f"{PYTHON} hello.py"); t1, _ = background(env, c1, a)
    result = []; t2 = threading.Thread(target=lambda: result.append(approve(env, c2, b))); t2.start(); time.sleep(1)
    assert "Waiting for another" in env.owner.calls(c2)[-1]["progress"]
    env.owner.call("POST", f"/api/tool-calls/{a['id']}/stop"); t1.join(10); t2.join(15); assert "Exit code 0" in env.owner.calls(c2)[-1]["result"]

def test_own_files_leave_repositories_out(env):
    settings(env); env.owner.call("PUT", "/api/files", json={"path": "mine.py", "content": "import os; print(os.listdir('.'))"})
    chat, call = ask(env, f"{PYTHON} mine.py", ""); approve(env, chat, call); assert "['mine.py']" in env.owner.calls(chat)[-1]["result"]

def test_runner_missing(env):
    settings(env); chat, call = ask(env, f"{PYTHON} hello.py"); env.runner.kill()
    assert env.owner.call("GET", "/api/commands")["available"] is False; approve(env, chat, call); assert "not running" in env.owner.calls(chat)[-1]["result"]
    env.runner.start(); assert env.owner.call("GET", "/api/commands")["available"] is True

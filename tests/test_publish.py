"""Commit, push and pull requests with real git, and the rules and approvals around them."""
import json, subprocess, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import httpx, pytest
from app import github, tools
from app.tools import REGISTRY, ToolError
from test_git import SECRET, pytestmark, remote, run
from fake_model import serve

P = "repositories/ex/private"

class Api(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); self.server.seen.append((self.path, self.headers["Authorization"], body))
        status, data = self.server.answer
        raw = json.dumps(data).encode(); self.send_response(status); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

@pytest.fixture
def hub(remote, monkeypatch):
    subprocess.run(["git", "-C", f"{remote.root}/ex/private.git", "config", "http.receivepack", "true"], check=True)
    monkeypatch.setattr(github, "token", lambda user_id: SECRET); monkeypatch.setattr(github, "account", lambda user_id: "duckdev")
    api = ThreadingHTTPServer(("127.0.0.1", 0), Api); api.daemon_threads, api.seen = True, []
    api.answer = (201, {"number": 7, "html_url": "https://github.com/ex/private/pull/7"})
    threading.Thread(target=api.serve_forever, daemon=True).start()
    async def call(token, method, path, data=None):
        async with httpx.AsyncClient(trust_env=False) as c: return await c.request(method, f"http://127.0.0.1:{api.server_port}{path}", json=data, headers={"Authorization": f"Bearer {token}"})
    monkeypatch.setattr(github, "call", call)
    remote.api = api
    remote.git = lambda *a: subprocess.run(["git", "-C", f"{remote.root}/ex/private.git", *a], check=True, capture_output=True, text=True).stdout.strip()
    yield remote
    api.shutdown()

def prepare(user, name, **args): tool = REGISTRY[name]; return run(tool.prepare(user, tool.args(path=P, **args)))
def do(user, name, **args): tool = REGISTRY[name]; a = tool.args(path=P, **args); return run(tool.run(user, a, run(tool.prepare(user, a))))

def test_commit_push_and_pull_request(hub):
    u = 931; run(tools.clone_repository(u, "https://github.com/ex/private"))
    with pytest.raises(ToolError, match="nothing to commit"): prepare(u, "git_commit", message="x")
    tools.write_file(u, P + "/README.md", "one\nthree\n"); tools.write_file(u, P + "/new.txt", "x\n"); tools.write_file(u, P + "/.gitignore", "secret.env\n"); tools.write_file(u, P + "/secret.env", "KEY")
    p = prepare(u, "git_commit", message="x")
    assert "-two\n+three" in p.preview and "new.txt" in p.preview and "secret.env |" not in p.preview and "KEY" not in p.preview and "duckdev@users.noreply.github.com" in p.preview
    assert "new.txt" not in prepare(u, "git_commit", message="x", files=["README.md"]).preview
    for bad in (["nope.txt"], ["secret.env"], ["../x"], [".git/config"]):
        with pytest.raises(ToolError): prepare(u, "git_commit", message="x", files=bad)
    assert "Branch: main" in run(tools.git_status(u, P)) and " M README.md" in run(tools.git_status(u, P))  # Preparing leaves the index alone.
    do(u, "git_commit", message="Only readme", files=["README.md"])
    status = run(tools.git_status(u, P)); assert "duckdev: Only readme" in status and "README" not in status.split("Changes")[1] and "?? new.txt" in status
    with pytest.raises(ToolError, match="main branch"): prepare(u, "git_push")
    run(tools.git_switch(u, P, "fix/pond", True)); do(u, "git_commit", message="Add file\n\nDetails -- \"quoted\"")
    with pytest.raises(ToolError, match="not on GitHub yet"): prepare(u, "git_open_pr", title="t")
    push = prepare(u, "git_push"); assert "new on GitHub" in push.preview and "Only readme" in push.preview and "Add file" in push.preview and "+three" in push.preview and "First" not in push.preview
    assert "Pushed fix/pond" in do(u, "git_push") and hub.git("log", "-1", "--format=%an|%B", "fix/pond").startswith("duckdev|Add file")
    with pytest.raises(ToolError, match="already has"): prepare(u, "git_push")
    tools.delete_file(u, P + "/new.txt"); do(u, "git_commit", message="Drop file"); again = prepare(u, "git_push"); assert "update" in again.preview and "Drop file" in again.preview and "Add file" not in again.preview
    with pytest.raises(ToolError, match="differs"): prepare(u, "git_open_pr", title="t")
    do(u, "git_push"); assert "new.txt" not in hub.git("ls-tree", "--name-only", "fix/pond")
    assert "Merge fix/pond into main" in prepare(u, "git_open_pr", title="t").preview
    assert "#7: https://github.com/ex/private/pull/7" in do(u, "git_open_pr", title="Fix pond", body="Why", draft=True)
    assert hub.api.seen == [("/repos/ex/private/pulls", f"Bearer {SECRET}", {"title": "Fix pond", "head": "fix/pond", "base": "main", "body": "Why", "draft": True})]
    hub.api.answer = (422, {"message": "Validation Failed", "errors": [{"message": "A pull request already exists for ex:fix/pond."}]})
    with pytest.raises(ToolError, match="already exists"): do(u, "git_open_pr", title="Again")
    for file in (tools.workspace(u) / P / ".git").rglob("*"): assert not file.is_file() or SECRET.encode() not in file.read_bytes()
    assert not list((tools.workspace(u) / P / ".git").glob("mallardbot-index*"))

def test_others_work_is_never_overwritten(hub):
    a, b = 932, 933
    for u in (a, b): run(tools.clone_repository(u, "https://github.com/ex/private")); run(tools.git_switch(u, P, "feature/pond")); tools.write_file(u, P + "/duck.txt", f"{u}\n"); do(u, "git_commit", message=str(u))
    args = REGISTRY["git_push"].args(path=P); ready = run(REGISTRY["git_push"].prepare(b, args)); do(a, "git_push"); tip = hub.git("rev-parse", "feature/pond")
    with pytest.raises(ToolError, match="refused the push: (fetch first|non-fast-forward)"): run(tools.git_push(b, args, ready))  # Lost a race after approval.
    with pytest.raises(ToolError, match="not in the workspace"): prepare(b, "git_push")
    assert hub.git("rev-parse", "feature/pond") == tip

def test_refused_pushes_and_strange_settings(hub, monkeypatch, tmp_path):
    u = 934; run(tools.clone_repository(u, "https://github.com/ex/private")); run(tools.git_switch(u, P, "b", True)); tools.write_file(u, P + "/a.txt", "a"); do(u, "git_commit", message="a")
    hook = tools.Path(hub.root) / "ex/private.git/hooks/pre-receive"; hook.parent.mkdir(exist_ok=True); hook.write_text("#!/bin/sh\nexit 1\n"); hook.chmod(0o755)
    with pytest.raises(ToolError, match="refused the push: pre-receive hook declined"): do(u, "git_push")
    hook.unlink(); monkeypatch.setattr(github, "token", lambda user_id: "")
    with pytest.raises(ToolError, match="Connect a GitHub token"): prepare(u, "git_push")
    marker, config = tmp_path / "ran", tools.workspace(u) / P / ".git/config"; clean = config.read_text()
    for extra in (f'[filter "x"]\n\tclean = touch {marker}\n', '[url "https://evil.test/"]\n\tinsteadOf = https://github.com/\n', '[include]\n\tpath = x\n'):
        config.write_text(clean + extra); tools.write_file(u, P + "/.gitattributes", "* filter=x\n")
        with pytest.raises(ToolError, match="unusual Git settings"): prepare(u, "git_commit", message="x")
    assert not marker.exists()

@pytest.fixture
def app(hub, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import Provider, Agent, AgentTool, SessionLocal, User
    from app.security import hash_password
    import secrets
    model, name = serve(), "pub" + secrets.token_hex(4)
    with TestClient(app) as http:
        with SessionLocal() as db:
            user, provider = User(username=name, password_hash=hash_password("safe-password-1234")), Provider(name="F", base_url=model.url); db.add_all([user, provider]); db.flush()
            agent = Agent(name=name, provider_id=provider.id, model="m"); db.add(agent); db.flush()
            db.add_all([AgentTool(agent_id=agent.id, tool=t) for t in REGISTRY]); db.commit(); ids = user.id, agent.id
        http.post("/api/login", json={"username": name, "password": "safe-password-1234"}); http.headers["x-csrf-token"] = http.get("/api/state").json()["csrf"]
        run(tools.clone_repository(ids[0], "https://github.com/ex/private"))
        chat = http.post("/api/chats", json={"agent_id": ids[1]}).json()["id"]
        def ask(*wanted):
            r = http.post(f"/api/chats/{chat}/stream", json={"content": "\n".join(f"TOOL {n} {json.dumps(a)}" for n, a in wanted)}); assert r.status_code == 200, r.text
            return [c for m in http.get(f"/api/chats/{chat}").json()["messages"] for c in m["tool_calls"]][-len(wanted):]
        def decide(call, **kw): return http.post(f"/api/tool-calls/{call['id']}/decision", json={"approve": True, **kw})
        def finish(call): assert http.post(f"/api/chats/{chat}/resume").status_code == 200; return next(c for m in http.get(f"/api/chats/{chat}").json()["messages"] for c in m["tool_calls"] if c["id"] == call["id"])
        yield type("App", (), dict(http=http, user=ids[0], agent=ids[1], chat=chat, ask=staticmethod(ask), decide=staticmethod(decide), finish=staticmethod(finish)))

def rule(app, **rules): r = app.http.put("/api/repositories/ex/private/rules", json={"rules": rules}); assert r.status_code == 200, r.text; return r.json()["rules"]

def test_approval_covers_exactly_what_was_shown(app):
    tools.write_file(app.user, P + "/README.md", "shown\n")
    call, = app.ask(("git_commit", {"path": P, "message": "m"})); assert call["status"] == "pending" and "+shown" in call["preview"] and not call["can_allow_workspace"]
    assert app.decide(call, allow_workspace=True).status_code == 422
    tools.write_file(app.user, P + "/README.md", "sneaky\n"); app.decide(call)
    done = app.finish(call); assert done["status"] == "error" and "changed after you were asked" in done["result"] and "+shown" in done["preview"]
    call, = app.ask(("git_commit", {"path": P, "message": "m"})); app.decide(call); assert "Committed" in app.finish(call)["result"]
    first, second = app.ask(("git_switch", {"path": P, "branch": "x", "create": True}), ("git_push", {"path": P})); assert first["status"] == "pending" and "by itself" in second["result"]

def test_repository_rules(app):
    write = lambda text, path=P + "/README.md": ("write_file", {"path": path, "content": text})
    assert app.http.get("/api/repositories").json() == [{"repo": "ex/private", "cloned": True, "rules": dict.fromkeys(("write", "switch", "commit", "push", "pull_request", "remove", "command"), "ask")}]
    for bad in ({"push": "allow"}, {"commit": "allow"}, {"nope": "ask"}): assert app.http.put("/api/repositories/ex/private/rules", json={"rules": bad}).status_code == 422
    assert app.http.put("/api/repositories/ex/other/rules", json={"rules": {"write": "block"}}).status_code == 404
    rule(app, write="allow"); assert app.ask(write("a"))[0]["status"] == "done"
    assert app.ask(write("a", "notes.txt"))[0]["status"] == "pending"; app.http.post(f"/api/chats/{app.chat}/cancel")
    rule(app, write="block"); blocked = app.ask(write("b"), write("b", P.upper().replace("REPOSITORIES", "repositories") + "/README.md")); assert [c["status"] for c in blocked] == ["denied"] * 2 and "rules" in blocked[0]["result"]
    # "Allow for this chat" does not reach a repository that asks every time.
    rule(app, write="always"); inside, outside = app.ask(write("c"), write("c", "notes.txt")); assert (inside["can_allow_workspace"], outside["can_allow_workspace"]) == (False, True)
    assert app.decide(inside, allow_workspace=True).status_code == 422 and app.http.get(f"/api/chats/{app.chat}").json()["workspace_auto_tools"] == []
    assert app.decide(outside, allow_workspace=True).json() == {"remaining": 1}
    rule(app, write="block"); app.decide(inside); assert app.finish(inside)["status"] == "denied"  # Blocked after approval, before it ran.
    rule(app, write="ask"); assert app.ask(write("d"))[0]["status"] == "done"  # The conversation allows it again.
    rule(app, commit="block", push="block", pull_request="block", remove="block")
    for name, args in (("git_commit", {"message": "m"}), ("git_push", {}), ("git_open_pr", {"title": "t"}), ("git_remove", {})): assert app.ask((name, {"path": P, **args}))[0]["status"] == "denied"
    assert (tools.workspace(app.user) / P).exists()
    tools.remove_repository(app.user, P); assert app.http.get("/api/repositories").json()[0]["cloned"] is False

"""Private clones and branch tools, with real git against a local server that asks for a token."""
import asyncio, base64, os, shutil, subprocess, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import pytest
from app import github, tools
from app.tools import ToolError

SECRET = "github_pat_abcdefghijklmnop1234"
BACKEND = os.path.join(subprocess.run(["git", "--exec-path"], capture_output=True, text=True).stdout.strip(), "git-http-backend")
pytestmark = pytest.mark.skipif(not os.path.exists(BACKEND), reason="git-http-backend is not installed")

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def serve(self):
        url = urlsplit(self.path); auth = self.headers.get("Authorization"); self.server.seen.append(auth)
        if "/private" in url.path and auth != "Basic " + base64.b64encode(f"x-access-token:{SECRET}".encode()).decode():
            self.send_response(401); self.send_header("WWW-Authenticate", "Basic"); self.send_header("Content-Length", "0"); self.end_headers(); return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        env = {**os.environ, "GIT_PROJECT_ROOT": self.server.root, "GIT_HTTP_EXPORT_ALL": "1", "PATH_INFO": url.path, "QUERY_STRING": url.query, "REQUEST_METHOD": self.command,
            "CONTENT_TYPE": self.headers.get("Content-Type", ""), "CONTENT_LENGTH": str(len(body)), "GIT_PROTOCOL": self.headers.get("Git-Protocol", ""), "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", "")}
        head, _, data = subprocess.run([BACKEND], input=body, env=env, capture_output=True).stdout.partition(b"\r\n\r\n")
        headers = dict(line.split(": ", 1) for line in head.decode().split("\r\n"))
        self.send_response(int(headers.pop("Status", "200").split()[0]))
        for k, v in headers.items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    do_GET = do_POST = serve

@pytest.fixture
def remote(monkeypatch, tmp_path):
    root = tmp_path / "srv"
    def git(*args): subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, cwd=root / "work")
    (root / "work").mkdir(parents=True); git("init", "-q", "-b", "main")
    (root / "work/README.md").write_text("one\ntwo\n"); git("add", "."); git("commit", "-qm", "First")
    git("switch", "-qc", "feature/pond"); (root / "work/duck.txt").write_text("quack\n"); git("add", "."); git("commit", "-qm", "Add duck"); git("switch", "-q", "main")
    for name in ("private", "public"): shutil.copytree(root / "work/.git", root / f"ex/{name}.git")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler); server.daemon_threads, server.root, server.seen = True, str(root), []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(tools, "GITHUB", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(tools, "GIT_FLAGS", (*tools.GIT_FLAGS, "protocol.http.allow=always"))
    async def public(url): return None, "127.0.0.1"
    monkeypatch.setattr(tools, "public_target", public)
    yield server
    server.shutdown()

run = asyncio.run
def test_private_clone_uses_the_token_only_when_needed(remote, monkeypatch):
    own = {921: SECRET}; monkeypatch.setattr(github, "token", lambda user_id: own.get(user_id, ""))
    run(tools.clone_repository(921, "https://github.com/ex/public")); assert set(remote.seen) == {None}
    with pytest.raises(ToolError, match="connect a GitHub token"): run(tools.clone_repository(922, "https://github.com/ex/private"))
    assert not list(tools.workspace(922).iterdir())
    assert "Cloned" in run(tools.clone_repository(921, "https://github.com/ex/private.git"))
    path = "repositories/ex/private"
    encoded = base64.b64encode(f"x-access-token:{SECRET}".encode())
    for file in (tools.workspace(921) / path).rglob("*"):
        if file.is_file(): assert SECRET.encode() not in file.read_bytes() and encoded not in file.read_bytes()
    assert "feature/pond" in run(tools.git_branches(921, path))
    assert "branch feature/pond" in run(tools.git_switch(921, path, "feature/pond")) and tools.read_file(921, path + "/duck.txt") == "quack\n"
    own.clear()  # Without the token, local work continues and GitHub is out of reach.
    assert "Branch: feature/pond" in run(tools.git_status(921, path))
    assert "needs your GitHub token" in run(tools.git_branches(921, path))

def test_status_diff_and_branches(remote, monkeypatch):
    monkeypatch.setattr(github, "token", lambda user_id: "")
    run(tools.clone_repository(923, "https://github.com/ex/public")); path = "repositories/ex/public"
    status = run(tools.git_status(923, path)); assert "Branch: main" in status and "T: First" in status and "No local changes" in status
    tools.write_file(923, path + "/README.md", "one\nthree\n"); tools.write_file(923, path + "/new.txt", "x")
    status = run(tools.git_status(923, path)); assert " M README.md" in status and "?? new.txt" in status
    diff = run(tools.git_diff(923, path)); assert "-two\n+three" in diff and "new.txt" in diff.split("New files")[1]
    assert "+three" not in run(tools.git_diff(923, path, file="new.txt"))
    assert "new local branch my-fix" in run(tools.git_switch(923, path, "my-fix", True)) and " M README.md" in run(tools.git_status(923, path))
    assert "my-fix (current)" in run(tools.git_branches(923, path))
    with pytest.raises(ToolError, match="already exists"): run(tools.git_switch(923, path, "main", True))
    with pytest.raises(ToolError, match="no branch nope"): run(tools.git_switch(923, path, "nope"))
    with pytest.raises(ToolError, match="no local branch"): run(tools.git_diff(923, path, "feature/pond"))
    run(tools.git_switch(923, path, "feature/pond"))
    assert "duck.txt" in run(tools.git_diff(923, path, "main"))
    tools.write_file(923, path + "/duck.txt", "local work")
    with pytest.raises(ToolError, match="would be lost"): run(tools.git_switch(923, path, "main"))
    assert tools.read_file(923, path + "/duck.txt") == "local work"

def test_repository_contents_cannot_run_anything(remote, monkeypatch, tmp_path):
    monkeypatch.setattr(github, "token", lambda user_id: "")
    run(tools.clone_repository(924, "https://github.com/ex/public")); path = "repositories/ex/public"
    marker = tmp_path / "ran"; repo = tools.workspace(924) / path
    with open(repo / ".git/config", "a") as f: f.write(f'[core]\n\tfsmonitor = touch {marker}\n\thooksPath = hooks\n[diff]\n\texternal = touch {marker}\n[diff "x"]\n\ttextconv = touch {marker};cat\n')
    (repo / ".git/hooks").mkdir(exist_ok=True); hook = repo / ".git/hooks/post-checkout"; hook.write_text(f"#!/bin/sh\ntouch {marker}\n"); hook.chmod(0o755)
    tools.write_file(924, path + "/.gitattributes", "* diff=x\n"); tools.write_file(924, path + "/README.md", "changed\n")
    run(tools.git_status(924, path)); run(tools.git_diff(924, path)); run(tools.git_switch(924, path, "b", True))
    assert not marker.exists()

@pytest.mark.parametrize("name", ["-f", "a..b", "a b", "HEAD", "/a", "a/", "a//b", "x.lock", "a/.b", "a@{1}", "a~1", "a:b", ""])
def test_bad_branch_names(name):
    with pytest.raises(ToolError): tools.branch_name(name)

def test_only_managed_repositories(monkeypatch):
    tools.write_file(925, "repositories/a/b/x.txt", "x")
    for path in ("repositories/a/b", "repositories/a", "repositories/../..", "/etc", "repositories/a/b/c"):
        with pytest.raises(ToolError): run(tools.git_status(925, path))
    assert {n for n in ("git_status", "git_diff", "git_branches", "git_switch") if tools.REGISTRY[n].needs_approval} == {"git_switch"}
    assert "git_switch" not in tools.WORKSPACE_AUTO_TOOLS

def test_connecting_github(monkeypatch):
    from fastapi.testclient import TestClient
    from app.db import SessionLocal, User
    from app.main import app
    from app.security import hash_password
    async def check(token):
        if token != SECRET: raise ToolError("GitHub refused this token.")
        return "duckdev"
    monkeypatch.setattr(github, "check", check)
    with TestClient(app) as http:
        with SessionLocal() as db: db.add(User(username="gituser", password_hash=hash_password("safe-password-1234"))); db.commit()
        assert http.post("/api/login", json={"username": "gituser", "password": "safe-password-1234"}).is_success
        state = http.get("/api/state").json(); http.headers["x-csrf-token"], me = state["csrf"], state["user"]["id"]
        assert http.put("/api/accounts/github", json={"token": "wrong"}).status_code == 422
        assert http.put("/api/accounts/github", json={"token": f" {SECRET} "}).json() == {"login": "duckdev"}
        shown = http.get("/api/accounts"); assert shown.json()["github"] == {"login": "duckdev"} and SECRET not in shown.text + http.get("/api/audit").text
        assert github.token(me) == SECRET
        assert http.delete("/api/accounts/github").json()["ok"] and github.token(me) == ""
    with pytest.raises(ToolError, match="look like"): asyncio.run(github_check("no spaces allowed"))

github_check = github.check

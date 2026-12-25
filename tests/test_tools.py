"""Workspace containment and SSRF rules."""
import asyncio, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from app import tools
from app.tools import ToolError

@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "a/../../x", ".hidden", "a//b", "a\\b", "a\x00b", "a\n", "", "a/b/c/d/e/f/g"])
def test_bad_paths(path):
    with pytest.raises(ToolError): tools.write_file(900, path, "x")

def test_symlink_and_quota(monkeypatch):
    root = tools.workspace(901)
    (root / "out").symlink_to("/etc")
    (root / "link").symlink_to("/etc/passwd")
    for path in ("out/passwd", "link"):
        with pytest.raises(ToolError): tools.read_file(901, path)
    assert tools.list_files(901) == []
    tools.write_file(901, "d/one", "1")
    with pytest.raises(ToolError): tools.write_file(901, "d/one/two", "1")
    monkeypatch.setattr(tools, "MAX_WORKSPACE_FILES", 1)
    with pytest.raises(ToolError): tools.write_file(901, "two", "2")
    tools.write_file(901, "d/one", "replaced")
    tools.delete_file(901, "d/one")
    assert not (root / "d").exists()

@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "2001:0:1::"])
def test_private_addresses(ip): assert not tools.is_public(ip)

def test_public_addresses(): assert tools.is_public("1.1.1.1") and tools.is_public("2606:4700:4700::1111")

@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://user:pw@example.com/", "http://example.com:22/", "http://2130706433/", "http://[::1]/", "nonsense"])
def test_bad_urls(url):
    with pytest.raises(ToolError): asyncio.run(tools.fetch_url(url))

def test_mixed_dns_answers_are_blocked(monkeypatch):
    async def mixed(host, port): return ["1.1.1.1", "10.0.0.5"]
    monkeypatch.setattr(tools, "resolve", mixed)
    with pytest.raises(ToolError, match="public internet"): asyncio.run(tools.fetch_url("http://example.com/"))

def test_fetch_pins_address_and_limits_redirects(monkeypatch):
    hosts = []
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            hosts.append(self.headers["Host"])
            target = {"/same": "/page", "/other": "http://elsewhere.test/"}.get(self.path)
            self.send_response(302 if target else 200)
            if target: self.send_header("Location", target)
            self.send_header("Content-Type", "image/png" if self.path == "/img" else "text/html"); self.end_headers()
            if not target: self.wfile.write(b"<p>Hello <b>duck</b></p><script>bad()</script>")
    server = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=server.serve_forever, daemon=True).start()
    async def local(host, port): return ["127.0.0.1"]
    monkeypatch.setattr(tools, "resolve", local); monkeypatch.setattr(tools, "is_public", lambda ip: True)
    monkeypatch.setattr(tools, "FETCH_PORTS", (80, server.server_port))
    base = f"http://site.test:{server.server_port}"
    assert asyncio.run(tools.fetch_url(base + "/same")) == "HTTP 200\nHello duck"
    assert hosts[-1] == f"site.test:{server.server_port}"
    with pytest.raises(ToolError, match="different site"): asyncio.run(tools.fetch_url(base + "/other"))
    with pytest.raises(ToolError, match="content type"): asyncio.run(tools.fetch_url(base + "/img"))

@pytest.mark.parametrize("url", ["https://github.com.evil.test/a/b", "https://user@github.com/a/b", "git@github.com:a/b", "file:///tmp/repo", "https://github.com/a/b?x=1", "https://github.com/a/b/extra", "https://github.com/a/..", "https://github.com:443/a/b", "https://github.com/a/-o"])
def test_unsafe_git_urls(url):
    with pytest.raises(ToolError):
        asyncio.run(tools.clone_repository(910, url))

def test_clone_and_remove(monkeypatch, tmp_path):
    # Fake only the transport; inspect the real subprocess arguments and filesystem.
    fake = tmp_path / "git"
    fake.write_text("""#!/bin/sh
for last do :; done
mkdir -p "$last/.git" "$last/.github"
printf 'ref: refs/heads/main' > "$last/.git/HEAD"
printf 'hello' > "$last/README.md"
printf 'workflow' > "$last/.github/check.yml"
""")
    fake.chmod(0o700)
    monkeypatch.setattr(tools.shutil, "which", lambda _: str(fake))
    async def public(url): return None, "1.1.1.1"
    monkeypatch.setattr(tools, "public_target", public)
    path = "repositories/example/project"
    assert "Cloned" in asyncio.run(tools.clone_repository(911, "https://github.com/Example/Project.git"))
    assert tools.read_file(911, path + "/README.md") == "hello"
    assert tools.read_file(911, path + "/.github/check.yml") == "workflow"
    assert tools.list_files(912) == []
    assert all("/.git/" not in f["path"] for f in tools.list_files(911))
    for name in (".git/HEAD", ".GIT/HEAD"):
        with pytest.raises(ToolError): tools.read_file(911, path + "/" + name)
        with pytest.raises(ToolError): tools.write_file(911, path + "/" + name, "bad")
    with pytest.raises(ToolError, match="already exists"):
        asyncio.run(tools.clone_repository(911, "https://github.com/example/project"))
    with pytest.raises(ToolError): tools.remove_repository(912, path)
    assert "Removed" in tools.remove_repository(911, path)
    assert tools.list_files(911) == []
    monkeypatch.setattr(tools, "MAX_WORKSPACE_BYTES", 1)
    with pytest.raises(ToolError, match="capacity"):
        asyncio.run(tools.clone_repository(911, "https://github.com/example/project"))
    assert not list(tools.workspace(911).glob(".clone-*"))
    assert not (tools.workspace(911)/path).exists()

def test_git_tools_require_approval():
    assert tools.REGISTRY["git_clone"].needs_approval
    assert tools.REGISTRY["git_remove"].needs_approval

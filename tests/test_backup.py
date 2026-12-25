"""Backups restore a complete, working installation and never damage an existing one."""
import io, json, subprocess, sys, tarfile
import pytest, sqlalchemy as sa
from conftest import environment, new_database
from fake_model import serve
from live import Server, User
from test_migrations import legacy, OLD_PASSWORD

OWNER = {"username": "owner", "password": "safe-password-1234"}

def backup(data, url, *args, ok=True, **kw):
    r = subprocess.run([sys.executable, "-m", "app.backup", *map(str, args)], env=environment(data, url), capture_output=True, **kw)
    assert (r.returncode == 0) is ok, r.stderr.decode()
    return r

@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    """A backup taken while the server is running."""
    data, model = tmp_path_factory.mktemp("source"), serve()
    server = Server(data)
    owner = User(server, "/api/bootstrap", OWNER)
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": model.url, "api_key": "sk-secret"})["id"]
    agent = owner.call("POST", "/api/agents", 201, json={"name": "Agent", "instructions": "Help", "provider_id": provider, "model": "m", "tools": ["read_file"]})["id"]
    chat = owner.chat(agent); owner.send(chat, "Hello ünïcode")
    owner.call("PUT", "/api/files", json={"path": "notes/a b.txt", "content": "duck"})
    owner.call("POST", "/api/schedules", 201, json={"name": "Daily", "agent_id": agent, "prompt": "Hi", "at_time": "08:00", "days": [0], "timezone": "America/New_York"})
    owner.call("POST", "/api/connectors", 201, json={"name": "Hook", "kind": "slack", "url": "https://hooks.example.test/x"})
    owner.call("POST", "/api/mcp-servers", 201, json={"name": "Desk", "url": "https://mcp.example.test/mcp", "token": "mcp-secret"})
    repo = data / "workspaces/1/repositories/example/project"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git/HEAD").write_text("ref: refs/heads/main")
    (repo / "README.md").write_text("example")
    file = tmp_path_factory.mktemp("out") / "backup.tar.gz"
    backup(data, server.database, "create", file)
    yield type("Saved", (), dict(file=file, model=model, agent=agent, chat=chat, data=data, url=server.database, server=server))
    server.kill()

def empty(tmp_path, name="target"):
    data = tmp_path / name; data.mkdir()
    return data, new_database(data)

def test_restore_gives_a_working_installation(saved, tmp_path):
    assert saved.file.stat().st_mode & 0o777 == 0o600
    backup(saved.data, saved.url, "create", saved.file, ok=False)  # Never overwrites a file.
    data, url = empty(tmp_path)
    first = Server(data, url); first.kill()  # A container that was started but never claimed.
    r = backup(data, url, "restore", "-", input=saved.file.read_bytes())
    assert b"1 accounts, 1 conversations, 3 workspace files" in r.stderr
    assert (data / "workspaces/1/repositories/example/project/.git/HEAD").read_text() == "ref: refs/heads/main"
    server = Server(data, url)
    try:
        owner = User(server, "/api/login", OWNER)
        assert owner.read(saved.chat)["messages"][0]["content"] == "Hello ünïcode"
        assert owner.http.get("/api/files/content", params={"path": "notes/a b.txt"}).text == "duck"
        assert owner.call("GET", "/api/schedules")[0]["name"] == "Daily"
        assert owner.call("GET", "/api/connectors")[0]["config"]["host"] == "hooks.example.test"
        desk = owner.call("GET", "/api/mcp-servers")[0]; assert desk["host"] == "mcp.example.test" and desk["has_token"]
        chat = owner.chat(saved.agent); assert chat > saved.chat
        assert owner.send(chat, "Again")[-1]["status"] == "completed"
        assert saved.model.seen[-1]["auth"] == "Bearer sk-secret"  # The key still opens stored secrets.
    finally: server.kill()
    backup(data, url, "restore", saved.file, ok=False)  # Refuses a claimed installation.

def test_sqlite_and_postgres_backups_are_interchangeable(saved, tmp_path):
    data = tmp_path / "lite"; data.mkdir()
    url = f"sqlite:///{data / 'x.sqlite3'}"
    backup(data, url, "restore", saved.file)
    backup(data, url, "create", tmp_path / "again.tar.gz")
    data2, url2 = empty(tmp_path)
    backup(data2, url2, "restore", tmp_path / "again.tar.gz")
    with sa.create_engine(url2).connect() as c: assert c.scalar(sa.text("SELECT content FROM messages ORDER BY id LIMIT 1")) == "Hello ünïcode"

@pytest.mark.parametrize("version", ["v0_1", "v0_2"])
def test_old_release_backup_restores_and_upgrades(tmp_path, version):
    old, url = empty(tmp_path, "old")
    legacy(url, version, old)
    backup(old, url, "create", tmp_path / "old.tar.gz")
    assert "alembic_version" not in sa.inspect(sa.create_engine(url)).get_table_names()  # Reading does not upgrade.
    data, url = empty(tmp_path)
    backup(data, url, "restore", tmp_path / "old.tar.gz")
    server = Server(data, url)
    try: assert User(server, "/api/login", {"username": "owner", "password": OLD_PASSWORD}).read(1)["title"] == "Old chat"
    finally: server.kill()

def rebuild(source, change):
    """Copy a backup, letting change(name, bytes) return [(name, bytes)]."""
    out = io.BytesIO()
    with tarfile.open(source) as src, tarfile.open(fileobj=out, mode="w:gz") as dst:
        for m in src:
            for name, data in change(m.name, src.extractfile(m).read()):
                info = tarfile.TarInfo(name); info.size = len(data); dst.addfile(info, io.BytesIO(data))
    return out.getvalue()

def test_damaged_or_hostile_backups_change_nothing(saved, tmp_path):
    data, url = empty(tmp_path)
    good = saved.file.read_bytes()
    link = io.BytesIO()
    with tarfile.open(fileobj=link, mode="w:gz") as t:
        info = tarfile.TarInfo("workspaces/1/x"); info.type = tarfile.SYMTYPE; info.linkname = "/etc/passwd"; t.addfile(info)
    bad = [b"junk", good[:len(good) // 2], link.getvalue(),
        rebuild(saved.file, lambda n, d: [(n, d)] + ([("workspaces/1/../../../evil", b"x")] if n == "encryption.key" else [])),
        rebuild(saved.file, lambda n, d: [(n, d.replace(b"duck", b"goose"))]),
        rebuild(saved.file, lambda n, d: [] if n == "encryption.key" else [(n, d)]),
        rebuild(saved.file, lambda n, d: [(n, d.replace(b'"revision": "0', b'"revision": "9'))])]
    for content in bad:
        assert b"Error:" in backup(data, url, "restore", "-", input=content, ok=False).stderr
        backup(data, url, "verify", "-", input=content, ok=False)
    assert [p.name for p in data.iterdir() if "sqlite3" not in p.name] == []
    backup(data, url, "verify", saved.file)
    backup(data, url, "restore", saved.file)

def test_create_refuses_when_the_key_is_lost(tmp_path):
    data, url = empty(tmp_path)
    legacy(url, "v0_2", data)
    (data / "encryption.key").unlink()
    assert b"provider 'Old'" in backup(data, url, "create", tmp_path / "x.tar.gz", ok=False).stderr
    assert not (tmp_path / "x.tar.gz").exists()

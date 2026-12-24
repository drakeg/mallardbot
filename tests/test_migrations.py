"""Fresh installs, adoption of v0.1 and v0.2 databases, and concurrent startup and owner setup."""
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx, pytest, sqlalchemy as sa
from conftest import ADMIN, environment, new_database
from live import Server, User

FIXTURES = Path(__file__).parent / "fixtures"
OLD_PASSWORD = "safe-password-1234"

def python(data, url, code):
    return subprocess.run([sys.executable, "-c", code], env=environment(data, url), capture_output=True, text=True)

def migrate(data, url, ok=True):
    r = python(data, url, "from app.db import migrate; migrate()")
    assert (r.returncode == 0) is ok, r.stderr
    return r.stderr

def drift(data, url):
    """Differences between the migrated database and the models."""
    r = python(data, url, """
import json
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from app.db import Base, engine
with engine.connect() as c: print(json.dumps([str(d) for d in compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)]))""")
    # Older installs hold temperature as FLOAT or DOUBLE depending on their SQLAlchemy version; both store 8-byte floats.
    return [d for d in json.loads(r.stdout) if "'temperature'" not in d]

def legacy(url, version, data):
    """Build a database exactly as an old release did, using the DDL its models produced, with an encrypted key."""
    r = python(data, url, f"from app.security import encrypt, hash_password; print(encrypt('sk-old')); print(hash_password('{OLD_PASSWORD}'))")
    secret, password = r.stdout.split()
    engine = sa.create_engine(url)
    with engine.begin() as c:
        for statement in (FIXTURES / f"{version}.{engine.dialect.name}.sql").read_text().split(";\n"):
            if statement.strip(): c.exec_driver_sql(statement)
        at = "2026-12-22 10:00:00"
        rows = [("users", "username, password_hash, role, enabled, created_at", ("owner", password, "owner", True, at)),
            ("providers", "name, base_url, encrypted_key, enabled", ("Old", "http://127.0.0.1:1/v1", secret, True)),
            ("agents", "name, description, instructions, provider_id, model, temperature, enabled", ("Old agent", "", "Help", 1, "m", .7, True)),
            ("chats", "user_id, agent_id, title, created_at", (1, 1, "Old chat", at)),
            ("messages", "chat_id, role, content, created_at", (1, "user", "Remember the duck", at)),
            ("audit", "actor_id, action, details, created_at", (None, "legacy", "", at))]
        if version == "v0_2":
            rows += [("runs", "chat_id, status, steps, error, created_at", (1, "completed", 1, "", at)), ("agent_tools", "agent_id, tool", (1, "read_file"))]
        for table, columns, values in rows:
            names = [f"v{i}" for i in range(len(values))]
            c.execute(sa.text(f"INSERT INTO {table} ({columns}) VALUES ({', '.join(':' + n for n in names)})"), dict(zip(names, values)))
    engine.dispose()

def test_fresh_database_matches_models_and_rerun_is_harmless(tmp_path):
    url = new_database(tmp_path)
    migrate(tmp_path, url); migrate(tmp_path, url)
    assert drift(tmp_path, url) == []

@pytest.mark.parametrize("version", ["v0_1", "v0_2"])
def test_old_database_is_adopted_with_its_data(tmp_path, version):
    url = new_database(tmp_path)
    legacy(url, version, tmp_path)
    server = Server(tmp_path, url)
    try:
        assert drift(tmp_path, url) == []
        owner = User(server, "/api/login", {"username": "owner", "password": OLD_PASSWORD})
        assert owner.read(1)["messages"][0]["content"] == "Remember the duck"
        assert owner.call("GET", "/api/providers")[0]["has_key"]
        assert owner.call("GET", "/api/agents")[0]["tools"] == (["read_file"] if version == "v0_2" else [])
        assert owner.chat(1) == 2  # New rows continue the old id sequence.
    finally: server.kill()

def test_partly_created_v0_2_tables_are_completed(tmp_path):
    url = new_database(tmp_path)
    legacy(url, "v0_1", tmp_path)
    with sa.create_engine(url).begin() as c: c.exec_driver_sql("CREATE TABLE agent_tools (agent_id INTEGER NOT NULL, tool VARCHAR(60) NOT NULL, PRIMARY KEY (agent_id, tool), FOREIGN KEY(agent_id) REFERENCES agents (id) ON DELETE CASCADE)")
    migrate(tmp_path, url)
    assert drift(tmp_path, url) == []

def test_foreign_and_newer_databases_are_refused_unchanged(tmp_path):
    url = new_database(tmp_path)
    engine = sa.create_engine(url)
    with engine.begin() as c: c.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT)")
    assert "not MallardBot's" in migrate(tmp_path, url, ok=False)
    assert sa.inspect(engine).get_table_names() == ["users"]
    (tmp_path / "newer").mkdir()
    url = new_database(tmp_path / "newer")
    migrate(tmp_path, url)
    with sa.create_engine(url).begin() as c: c.exec_driver_sql("UPDATE alembic_version SET version_num='9999'")
    assert "9999" in migrate(tmp_path, url, ok=False)

def test_failed_migration_rolls_back_everything(tmp_path):
    url = new_database(tmp_path)
    legacy(url, "v0_1", tmp_path)
    engine = sa.create_engine(url)
    with engine.begin() as c: c.exec_driver_sql("CREATE TABLE schedules (id INTEGER PRIMARY KEY)")  # Makes the last migration fail.
    before = sorted(sa.inspect(engine).get_table_names())
    migrate(tmp_path, url, ok=False)
    assert sorted(sa.inspect(engine).get_table_names()) == before

@pytest.mark.parametrize("version", [None, "v0_1"])
def test_processes_starting_together_migrate_once(tmp_path, version):
    url = new_database(tmp_path)
    if version: legacy(url, version, tmp_path)
    with ThreadPoolExecutor(5) as pool: list(pool.map(lambda _: migrate(tmp_path, url), range(5)))
    assert drift(tmp_path, url) == []

def test_concurrent_owner_setup_has_one_winner(tmp_path):
    """Two processes and many requests, all claiming the same new installation with different names."""
    url = new_database(tmp_path)
    servers = [Server(tmp_path, url), Server(tmp_path, url)]
    try:
        def claim(i):
            return httpx.post(servers[i % 2].url + "/api/bootstrap", json={"username": f"owner{i}", "password": OLD_PASSWORD}, timeout=60).status_code
        with ThreadPoolExecutor(20) as pool: codes = list(pool.map(claim, range(20)))
        assert sorted(codes) == [201] + [409] * 19
        with sa.create_engine(url).connect() as c:
            assert [c.scalar(sa.text(f"SELECT COUNT(*) FROM {t}")) for t in ("users", "providers", "login_sessions")] == [1, 1, 1]
    finally:
        for s in servers: s.kill()

@pytest.mark.skipif(not ADMIN, reason="PostgreSQL only")
def test_postgres_accepts_text_with_nul(tmp_path):
    from fake_model import serve
    server = Server(tmp_path)
    try:
        owner = User(server, "/api/bootstrap", {"username": "owner", "password": OLD_PASSWORD})
        owner.call("PUT", "/api/providers/1", json={"name": "Fake", "base_url": serve().url})
        agent = owner.call("POST", "/api/agents", 201, json={"name": "Agent", "instructions": "Help", "provider_id": 1, "model": "m"})["id"]
        chat = owner.chat(agent)
        assert owner.send(chat, "a\x00b")[-1]["status"] == "completed"
        assert owner.read(chat)["messages"][0]["content"] == "ab"
    finally: server.kill()

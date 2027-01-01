"""Backup and restore from the browser: on a new installation and over one in use."""
import time
import pytest
from fake_model import serve
from live import Server, User
from test_backup import rebuild

OWNER = {"username": "owner", "password": "safe-password-1234"}
GZIP = {"content-type": "application/gzip"}

def claim(data, name="owner", title="Hello", **env):
    server = Server(data, **env); owner = User(server, "/api/bootstrap", {**OWNER, "username": name})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": serve().url, "api_key": f"sk-{name}"})["id"]
    agent = owner.call("POST", "/api/agents", 201, json={"name": "Agent", "instructions": "x", "provider_id": provider, "model": "m"})["id"]
    chat = owner.chat(agent); owner.send(chat, title); owner.call("PUT", "/api/files", json={"path": f"{name}.txt", "content": name})
    return server, owner, agent

def download(owner, **extra):
    r = owner.http.post("/api/backup", json={"password": OWNER["password"], **extra}); assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text; return r.content

def leftovers(data): return [p.name for p in data.iterdir() if p.name.startswith((".backup-", ".upload-", ".restore-", ".replaced-"))]

def test_backup_needs_the_owner_and_password(tmp_path):
    server, owner, _ = claim(tmp_path)
    try:
        owner.call("POST", "/api/users", 201, json={"username": "boss", "password": "safe-password-1234", "role": "admin"}); boss = User(server, "/api/login", {**OWNER, "username": "boss"})
        for path, body in (("/api/backup", {"password": OWNER["password"]}), ("/api/restore", {"upload": "x", "password": OWNER["password"]})): boss.call("POST", path, 403, json=body)
        assert boss.http.post("/api/restore/check", content=b"x", headers=GZIP).status_code == 403 and boss.http.get("/api/backups").status_code == 403
        import httpx; assert httpx.post(server.url + "/api/restore/check", content=b"x", headers=GZIP).status_code == 401
        owner.call("POST", "/api/backup", 403, json={"password": "wrong"}); owner.call("POST", "/api/backup", 404, json={"password": OWNER["password"], "name": "../encryption.key"})
        assert download(owner)[:2] == b"\x1f\x8b"; time.sleep(.3); assert not leftovers(tmp_path)
        for _ in range(10): owner.call("POST", "/api/backup", 403, json={"password": "wrong"})
        owner.call("POST", "/api/backup", 429, json={"password": OWNER["password"]})
    finally: server.kill()

def test_restore_into_a_new_installation(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"; a.mkdir(); b.mkdir()
    old, owner, _ = claim(a); saved = download(owner); old.kill(); new = Server(b)
    import httpx
    with httpx.Client(base_url=new.url, timeout=30) as http:
        try:
            assert http.post("/api/restore/check", content=saved).status_code == 415  # What another site could send.
            assert http.post("/api/restore/check", content=saved[:-50], headers=GZIP).status_code == 422 and not leftovers(b)
            check = http.post("/api/restore/check", content=saved, headers=GZIP).json(); assert (check["accounts"], check["conversations"], check["files"]) == (1, 1, 1)
            assert http.get("/api/state").json()["claimed"] is False and http.post("/api/restore", json={"upload": "wrong"}).status_code == 404
            assert http.post("/api/restore", json={"upload": check["upload"]}).json() == {"ok": True, "saved": ""}
            back = User(new, "/api/login", OWNER); assert back.http.get("/api/files/content", params={"path": "owner.txt"}).text == "owner" and not leftovers(b)
            assert back.call("GET", "/api/chats")[0]["title"] == "Hello"
            assert http.post("/api/restore/check", content=saved, headers=GZIP).status_code == 401  # Claimed now.
        finally: new.kill()

def test_restore_over_an_installation_in_use(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"; a.mkdir(); b.mkdir()
    old, first, _ = claim(a, title="From A"); saved = download(first); old.kill()
    server, owner, agent = claim(b, "second", "From B", MALLARDBOT_SCHEDULER_POLL="0.2")
    try:
        slow = owner.chat(agent); streaming = owner.http.build_request("POST", f"/api/chats/{slow}/stream", json={"content": "SLOW"})
        check = owner.http.post("/api/restore/check", content=saved, headers=GZIP).json()
        owner.call("POST", "/api/restore", 403, json={"upload": check["upload"], "password": "wrong"})
        other = owner.http.send(streaming, stream=True); next(other.iter_raw())  # An answer in progress does not hold it up.
        done = owner.call("POST", "/api/restore", json={"upload": check["upload"], "password": OWNER["password"]}); other.close()
        assert owner.http.get("/api/chats").status_code == 401 and not leftovers(b)
        back = User(server, "/api/login", OWNER); assert [c["title"] for c in back.call("GET", "/api/chats")] == ["From A"] and [f["path"] for f in back.call("GET", "/api/files")] == ["owner.txt"]
        chat = back.chat(1); assert back.send(chat, "Still works")[-1]["status"] == "completed"
        # The state from before is kept, and goes back in the same way.
        assert [x["name"] for x in back.call("GET", "/api/backups")] == [done["saved"]]; earlier = download(back, name=done["saved"])
        bad = rebuild_bytes(earlier, tmp_path); assert back.http.post("/api/restore/check", content=bad, headers=GZIP).status_code == 422
        check = back.http.post("/api/restore/check", content=earlier, headers=GZIP).json(); back.call("POST", "/api/restore", json={"upload": check["upload"], "password": OWNER["password"]})
        again = User(server, "/api/login", {**OWNER, "username": "second"}); assert {c["title"] for c in again.call("GET", "/api/chats")} == {"From B", "SLOW"}
        server.kill(); (b / ".upload-old").write_text("x"); server.start(); assert not leftovers(b); User(server, "/api/login", {**OWNER, "username": "second"})
    finally: server.kill()

def rebuild_bytes(content, folder):
    (folder / "x.tar.gz").write_bytes(content); return rebuild(folder / "x.tar.gz", lambda n, d: [(n, d.replace(b"second", b"thirds"))])

def test_failed_replacement_puts_everything_back(tmp_path, monkeypatch):
    import subprocess, sys
    from conftest import environment
    server, owner, _ = claim(tmp_path); file = tmp_path.parent / (tmp_path.name + ".tar.gz"); file.write_bytes(download(owner)); server.kill(); key = (tmp_path / "encryption.key").read_bytes()
    code = "import os,sys\nfrom app import backup\nreal=os.rename\ndef broken(a,b):\n if str(b).endswith('workspaces') and '.restore-' in str(a): raise OSError('disk')\n real(a,b)\nos.rename=broken\ntry: backup.restore(open(sys.argv[1],'rb'),replace=True)\nexcept OSError: print('failed')"
    assert subprocess.run([sys.executable, "-c", code, str(file)], env=environment(tmp_path, server.database), capture_output=True, text=True).stdout == "failed\n"
    assert (tmp_path / "encryption.key").read_bytes() == key and not leftovers(tmp_path); server.start()
    try: assert User(server, "/api/login", OWNER).http.get("/api/files/content", params={"path": "owner.txt"}).text == "owner"
    finally: server.kill()

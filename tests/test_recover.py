"""Password recovery from the server while the app is running."""
import os, pty, subprocess, sys
from conftest import environment
from live import Server, User

def recover(server, *args, text="", ok=True):
    r = subprocess.run([sys.executable, "-m", "app.recover", *args], input=text, env=environment(server.data, server.database), capture_output=True, text=True)
    assert (r.returncode == 0) is ok, r.stderr
    return r.stdout + r.stderr

def test_recovery(tmp_path):
    assert "No MallardBot database" in recover(type("S", (), {"data": tmp_path / "none", "database": f"sqlite:///{tmp_path}/none.sqlite3"}), ok=False)
    server = Server(tmp_path / "data")
    try:
        assert "no owner yet" in recover(server, ok=False)
        owner = User(server, "/api/bootstrap", {"username": "owner", "password": "forgotten-password"})
        owner.call("POST", "/api/users", 201, json={"username": "mate", "password": "member-password-1"})
        assert recover(server, "--list").splitlines() == ["owner (owner)", "mate (member)"]
        assert "Nothing was changed" in recover(server, text="short\n", ok=False); assert "no account named" in recover(server, "nobody", text="long-enough-password\n", ok=False)
        assert owner.http.get("/api/agents").status_code == 200
        out = recover(server, text="brand-new-password\n"); assert "Sign in as owner" in out and "brand-new" not in out
        assert owner.http.get("/api/agents").status_code == 401  # Signed out everywhere.
        assert owner.http.post("/api/login", json={"username": "owner", "password": "forgotten-password"}).status_code == 401
        owner = User(server, "/api/login", {"username": "owner", "password": "brand-new-password"})
        assert "account.recovered" in [a["action"] for a in owner.call("GET", "/api/audit")]
        owner.call("PUT", "/api/users/2", json={"role": "member", "enabled": False})
        assert "disabled" in recover(server, "mate", text="another-password-1\n")
    finally: server.kill()

def test_typed_password_is_hidden_and_repeated(tmp_path):
    server = Server(tmp_path / "data")
    try:
        User(server, "/api/bootstrap", {"username": "owner", "password": "forgotten-password"})
        for typed, code in ((b"typed-password-12\ndifferent-pass-12\n", 1), (b"typed-password-12\ntyped-password-12\n", 0)):
            pid, fd = pty.fork()
            if not pid: os.execvpe(sys.executable, [sys.executable, "-m", "app.recover"], environment(server.data, server.database))
            seen = b""
            for line in typed.splitlines(keepends=True):
                while not seen.endswith((b"): ", b"again: ", b"it: ")): seen += os.read(fd, 1000)
                os.write(fd, line); seen += b"."
            try:
                while chunk := os.read(fd, 1000): seen += chunk
            except OSError: pass
            assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == code and b"typed-password" not in seen
        User(server, "/api/login", {"username": "owner", "password": "typed-password-12"})
    finally: server.kill()

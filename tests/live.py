"""A real server process and signed-in API clients for tests."""
import json, socket, subprocess, sys, time
import httpx
from conftest import environment, new_database

class Server:
    def __init__(self, data, url=None, **env):
        self.data, self.database, self.env = data, url or new_database(data), env
        with socket.socket() as s: s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.start()
    def start(self, wait=True):
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(self.port), "--log-level", "warning"],
            env=environment(self.data, self.database, **self.env))
        if wait: self.wait()
    def wait(self):
        for _ in range(200):
            try: httpx.get(self.url + "/healthz"); return
            except httpx.TransportError: time.sleep(.1)
        raise RuntimeError("server did not start")
    def kill(self): self.proc.kill(); self.proc.wait()

class User:
    def __init__(self, server, path, creds):
        self.http = httpx.Client(base_url=server.url, timeout=30)
        assert self.http.post(path, json=creds).is_success
        self.http.headers["x-csrf-token"] = self.http.get("/api/state").json()["csrf"]
    def call(self, method, path, status=200, **kw):
        r = self.http.request(method, path, **kw); assert r.status_code == status, r.text
        return r.json()
    def run(self, path, body=None):
        r = self.http.post(path, json=body); assert r.status_code == 200, r.text
        return [json.loads(x) for x in r.text.splitlines()]
    def chat(self, agent): return self.call("POST", "/api/chats", 201, json={"agent_id": agent})["id"]
    def read(self, chat): return self.call("GET", f"/api/chats/{chat}")
    def send(self, chat, text): return self.run(f"/api/chats/{chat}/stream", {"content": text})
    def calls(self, chat): return [c for m in self.read(chat)["messages"] for c in m["tool_calls"]]

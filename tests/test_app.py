"""API end-to-end regression: bootstrap, permissions, model routing, persistence."""
from fastapi.testclient import TestClient
from app.main import app
from app.db import SessionLocal, Setting, migrate

migrate()

client = TestClient(app)
OWNER = {"username": "operator", "password": "safe-password-1234"}

def sign_in(c, creds=OWNER):
    r = c.post("/api/login", json=creds)
    assert r.status_code == 200, r.text
    return c.get("/api/state").json()["csrf"]

def post(c, url, data=None, method="POST"):
    csrf = c.get("/api/state").json().get("csrf", "")
    return c.request(method, url, json=data, headers={"x-csrf-token": csrf})

def test_01_first_run_bootstrap_and_security():
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/api/state").json()["claimed"] is False
    assert client.post("/api/bootstrap", json=OWNER).status_code == 201
    state = client.get("/api/state").json()
    assert state["claimed"] is True
    assert state["user"]["role"] == "owner"
    assert client.post("/api/bootstrap", json={"username":"thief","password":"another-password-1234"}).status_code == 409
    assert client.post("/api/providers", json={"name":"Bad","base_url":"http://localhost:1234/v1"}).status_code == 403
    assert post(client, "/api/logout").status_code == 200
    assert client.get("/api/state").json()["user"] is None
    assert client.get("/api/users").status_code == 401
    assert client.post("/api/login", json={"username":"operator","password":"not-the-correct-one"}).status_code in (401,422)
    sign_in(client)

def test_02_model_and_agent_crud_and_security():
    r = post(client, "/api/providers", {"name":"Test local model","base_url":"http://localhost:1234/v1","api_key":"supersecret"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["has_key"] and "supersecret" not in str(p)
    assert "supersecret" not in str(client.get("/api/providers").json())
    assert post(client, "/api/providers", {"name":"LAN Ollama","base_url":"http://192.168.10.8:11434/v1"}).status_code == 201
    assert post(client, "/api/providers", {"name":"LAN inference","base_url":"http://10.24.1.12:3000/v1"}).status_code == 201
    assert post(client, "/api/providers", {"name":"Bad host","base_url":"http://169.254.169.254/v1"}).status_code == 422
    assert post(client, "/api/providers", {"name":"Bad URL","base_url":"file:///tmp"}).status_code == 422
    agent={"name":"Research","description":"Answers questions","instructions":"Be concise","provider_id":p["id"],"model":"local-test","temperature":0.3,"enabled":True}
    a=post(client, "/api/agents", agent)
    assert a.status_code == 201, a.text
    agent_id=a.json()["id"]
    assert post(client, f"/api/agents/{agent_id}", {**agent,"name":"Editor"}, method="PUT").status_code == 200
    chat=post(client, "/api/chats", {"agent_id":agent_id})
    assert chat.status_code == 201
    assert post(client, f"/api/agents/{agent_id}", method="DELETE").status_code == 409
    assert post(client, f"/api/providers/{p['id']}", method="DELETE").status_code == 409

def test_03_chat_and_real_provider_contract():
    from fake_model import serve
    model=serve()
    p=client.get("/api/providers").json()[1]
    assert post(client, f"/api/providers/{p['id']}", {"name":p["name"],"base_url":model.url}, method="PUT").status_code == 200
    chat_id=client.get("/api/chats").json()[0]["id"]
    r=post(client, f"/api/chats/{chat_id}/messages", {"content":"Hello from the test"})
    assert r.status_code == 200, r.text
    assert r.json()["content"]=="Confirmed local model response"
    sent=model.seen[0]
    assert sent["path"]=="/v1/chat/completions"
    assert sent["body"]["model"]=="local-test"
    assert "tools" not in sent["body"]
    assert sent["auth"]=="Bearer supersecret"
    message=client.get(f"/api/chats/{chat_id}").json()["messages"]
    assert [m["role"] for m in message]==["user","assistant"]
    assert client.get("/api/chats").json()[0]["title"]=="Hello from the test"

def test_04_admin_roles_branding_and_sessions():
    r=post(client,"/api/settings",{"site_name":"Custom Workshop","accent_color":"#12ab34"},method="PUT")
    assert r.status_code==200
    with SessionLocal() as db:
        assert db.get(Setting,"site_name").value=="Custom Workshop"
    result=post(client,"/api/users",{"username":"teammate","password":"member-password-5678","role":"member"})
    assert result.status_code==201
    with TestClient(app) as member:
        assert member.post("/api/login",json={"username":"teammate","password":"member-password-5678"}).status_code==200
        state=member.get("/api/state").json()
        assert state["user"]["role"]=="member"
        assert member.get("/api/users").status_code==403
        assert post(member,"/api/agents",{"name":"Hacker","instructions":"x","provider_id":1,"model":"x"}).status_code==403
        assert member.get("/api/chats/1").status_code==404
        admin_update=post(client,f"/api/users/{result.json()['id']}",{"enabled":False,"role":"member"},method="PUT")
        assert admin_update.status_code==200
        assert member.get("/api/agents").status_code==401
    assert post(client,"/api/users/1",{"role":"member","enabled":False},method="PUT").status_code==403

def test_05_password_change_logout_session_revocation():
    with TestClient(app) as other:
        sign_in(other)
        r=post(client,"/api/profile/password",{"old_password":OWNER["password"],"new_password":"new-safe-password-8765"})
        assert r.status_code==200
        assert other.get("/api/agents").status_code==401
    assert post(client,"/api/logout").status_code==200
    assert client.get("/api/agents").status_code==401
    assert client.post("/api/login",json=OWNER).status_code==401
    assert client.post("/api/login",json={**OWNER,"password":"new-safe-password-8765"}).status_code==200


def test_06_model_discovery_diagnostics(monkeypatch):
    import httpx
    from app import main
    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, *args, **kwargs):
            if isinstance(self.result, Exception): raise self.result
            return self.result
    fake = FakeClient()
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kwargs: fake)
    url = "/api/providers/1/models"
    for status, data, expected in [(401, {}, "credentials"), (404, {}, "manually"), (200, [], "unsupported"), (200, {"data": None}, "unsupported")]:
        fake.result = httpx.Response(status, json=data, request=httpx.Request("GET", "http://localhost"))
        r = client.get(url)
        assert r.status_code == 502 and expected in r.json()["detail"]
    fake.result = httpx.ReadTimeout("timeout")
    assert "timed out" in client.get(url).json()["detail"]
    fake.result = httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}, {"id": "a"}, {"id": " "}, None]}, request=httpx.Request("GET", "http://localhost"))
    assert client.get(url).json() == {"models": ["a", "b"]}


def test_07_private_agent_memory():
    from fake_model import serve
    agent = client.get("/api/agents").json()[0]
    url = f"/api/agents/{agent['id']}/memory"
    assert client.get(url).json() == {"content": ""}
    assert post(client, url, {"content": "Prefer metric units"}, method="PUT").status_code == 200
    assert client.get(url).json()["content"] == "Prefer metric units"
    member = {"username": "memory-member", "password": "member-password-1234"}
    assert post(client, "/api/users", {**member, "role": "member"}).status_code == 201
    with TestClient(app) as other:
        sign_in(other, member)
        assert other.get(url).json() == {"content": ""}
        assert post(other, url, {"content": "Other preference"}, method="PUT").status_code == 200
    model = serve()
    provider = client.get("/api/providers").json()[1]
    assert post(client, f"/api/providers/{provider['id']}", {"name": provider["name"], "base_url": model.url}, method="PUT").status_code == 200
    chat = post(client, "/api/chats", {"agent_id": agent["id"]}).json()["id"]
    assert post(client, f"/api/chats/{chat}/messages", {"content": "Hello"}).status_code == 200
    system = model.seen[0]["body"]["messages"][0]["content"]
    assert "Prefer metric units" in system and "Other preference" not in system
    assert post(client, url, {"content": ""}, method="PUT").status_code == 200
    assert client.get(url).json() == {"content": ""}
    model.shutdown()


def test_08_flock_avatar():
    agent = client.get("/api/agents").json()[0]
    assert agent["avatar"] == "mallard"
    url = f"/api/agents/{agent['id']}"
    assert post(client, url, {**agent, "avatar": "developer"}, method="PUT").json()["avatar"] == "developer"
    assert client.get("/api/agents").json()[0]["avatar"] == "developer"
    assert post(client, url, {**agent, "avatar": "../invalid"}, method="PUT").status_code == 422
    agent.pop("avatar")
    assert post(client, url, agent, method="PUT").json()["avatar"] == "developer"
    assert client.get("/static/ducks/developer.svg").status_code == 200

"""Forwarded headers are believed only from a listed proxy, and the public host is enforced."""
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from app.proxy import EdgeConfig, EdgeMiddleware

def client(peer="10.0.0.2", **config):
    app = FastAPI()
    app.add_middleware(EdgeMiddleware, config=EdgeConfig(**config))
    @app.api_route("/", methods=["GET", "POST"])
    @app.get("/healthz")
    def seen(request: Request): return [request.client.host, request.url.scheme]
    return TestClient(app, client=(peer, 1234), base_url="http://ai.example.com")

def test_untrusted_peer_cannot_choose_address_or_scheme():
    spoof = {"X-Forwarded-For": "1.2.3.4", "X-Forwarded-Proto": "https"}
    assert client().get("/", headers=spoof).json() == ["10.0.0.2", "http"]
    assert client(trusted="10.0.0.3").get("/", headers=spoof).json() == ["10.0.0.2", "http"]

@pytest.mark.parametrize("chain,expected", [("203.0.113.9", "203.0.113.9"), ("6.6.6.6, 203.0.113.9", "203.0.113.9"),
    ("6.6.6.6, 203.0.113.9, 10.0.0.7", "203.0.113.9"), ("203.0.113.9:5555", "203.0.113.9"), ("[2001:db8::5]:443", "2001:db8::5"),
    ("2001:db8::5", "2001:db8::5"), ("::ffff:203.0.113.9", "203.0.113.9"), ("garbage, 203.0.113.9", "203.0.113.9")])
def test_trusted_chain_uses_last_untrusted_hop(chain, expected):
    c = client(trusted="10.0.0.0/24")
    assert c.get("/", headers={"X-Forwarded-For": chain, "X-Forwarded-Proto": "https"}).json() == [expected, "https"]

@pytest.mark.parametrize("headers", [{"X-Forwarded-For": "nonsense"}, {"X-Forwarded-For": ""}, {"X-Forwarded-For": "1.2.3.4,"}, {"X-Forwarded-Proto": "javascript"}])
def test_malformed_headers_from_trusted_proxy_are_rejected(headers):
    assert client(trusted="10.0.0.2").get("/", headers=headers).status_code == 400

def test_repeated_header_lines_are_one_chain():
    c = client(trusted="10.0.0.2")
    assert c.get("/", headers=[("X-Forwarded-For", "6.6.6.6"), ("X-Forwarded-For", "203.0.113.9")]).json()[0] == "203.0.113.9"

def test_public_host_and_origin():
    c = client(public_url="https://ai.example.com")
    assert c.get("/").status_code == 200
    assert c.get("/", headers={"Host": "AI.example.com:443"}).status_code == 200
    for host in ("evil.test", "ai.example.com:8443", "ai.example.com.evil.test", "x@ai.example.com", "ai.example.com/x", ""):
        assert c.get("/", headers={"Host": host}).status_code == 400, host
    assert c.get("/healthz", headers={"Host": "127.0.0.1:8080"}).status_code == 200
    assert c.post("/", headers={"Origin": "https://ai.example.com"}).status_code == 200
    for origin in ("https://evil.test", "http://ai.example.com", "null"):
        assert c.post("/", headers={"Origin": origin}).status_code == 400, origin

def test_security_headers():
    c = client(trusted="10.0.0.2")
    plain, tls = c.get("/").headers, c.get("/", headers={"X-Forwarded-Proto": "https"}).headers
    assert plain["x-frame-options"] == "DENY" and "strict-transport-security" not in plain and "strict-transport-security" in tls

@pytest.mark.parametrize("config", [{"trusted": "*"}, {"trusted": "0.0.0.0/0"}, {"trusted": "::/0"}, {"trusted": "proxy"},
    {"public_url": "ai.example.com"}, {"public_url": "https://ai.example.com/app"}, {"public_url": "https://"}, {"public_url": "https://a:b@c"}])
def test_unsafe_configuration_stops_startup(config):
    with pytest.raises(ValueError): EdgeConfig(**config)

def test_cookie_and_login_throttle_follow_the_real_client(tmp_path):
    from live import Server
    import httpx
    server = Server(tmp_path, MALLARDBOT_TRUSTED_PROXIES="127.0.0.1", MALLARDBOT_PUBLIC_URL="https://ai.example.com")
    try:
        def post(path, ip, **body): return httpx.post(server.url + path, json=body, headers={"Host": "ai.example.com", "Origin": "https://ai.example.com", "X-Forwarded-For": f"9.9.9.9, {ip}", "X-Forwarded-Proto": "https"})
        creds = {"username": "owner", "password": "safe-password-1234"}
        assert "Secure" in post("/api/bootstrap", "203.0.113.1", **creds).headers["set-cookie"]
        for _ in range(10): assert post("/api/login", "203.0.113.2", **{**creds, "password": "wrong-password-1"}).status_code == 401
        assert post("/api/login", "203.0.113.2", **creds).status_code == 429
        assert post("/api/login", "203.0.113.3", **creds).status_code == 200
    finally: server.kill()

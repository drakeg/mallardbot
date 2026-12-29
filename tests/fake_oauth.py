"""An MCP server with its own sign-in server: metadata, registration, PKCE, refresh rotation and revocation."""
import base64, hashlib, json, secrets, threading
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse
from fake_mcp import Handler, default_tools

class OAuthHandler(Handler):
    def do_GET(self):
        s, url = self.server, urlparse(self.path); base = s.base
        if url.path == "/.well-known/oauth-protected-resource/mcp": return self.reply(200, {"resource": s.resource or s.url, "authorization_servers": [base + "/as"], "scopes_supported": ["tickets"]})
        if url.path == "/.well-known/oauth-authorization-server/as":
            return self.reply(200, {"issuer": base + "/as", "authorization_endpoint": base + "/authorize?theme=duck", "token_endpoint": base + "/token", "registration_endpoint": base + "/register",
                "revocation_endpoint": base + "/revoke", "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": s.methods, "scopes_supported": ["tickets", "offline_access"],
                "authorization_response_iss_parameter_supported": True, **s.meta})
        if url.path == "/authorize":
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            client = s.clients.get(q["client_id"])
            if not client or q["redirect_uri"] not in client["redirect_uris"] or q["code_challenge_method"] != "S256" or q["resource"] != s.url: return self.reply(400, {"error": "bad request"})
            code = secrets.token_hex(8); s.codes[code] = {**q, "login": s.login}
            return self.reply(302, Location=q["redirect_uri"] + "?" + urlencode({"code": code, "state": q["state"], "iss": base + "/as"}))
        self.reply(404, {})
    def do_POST(self):
        s, path = self.server, urlparse(self.path).path
        if path == "/mcp":
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if token not in s.access or s.scope_error: self.close_connection = True  # The request body is not read.
            if token not in s.access: return self.reply(401, {}, WWW_Authenticate=f'Bearer resource_metadata="{s.base}/.well-known/oauth-protected-resource/mcp", scope="tickets"')
            s.logins.append(s.access[token])
            if s.scope_error: return self.reply(403, {}, WWW_Authenticate='Bearer error="insufficient_scope", scope="admin"')
            return super().do_POST()
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if path == "/register":
            data = json.loads(raw); found = {**data, "client_id": "client-" + secrets.token_hex(4)}
            if data["token_endpoint_auth_method"] != "none": found["client_secret"] = "client/secret+value"
            s.clients[found["client_id"]] = found; s.registered += 1
            return self.reply(201, found)
        form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        s.forms.append((path, form))
        if path == "/revoke": s.access.pop(form["token"], None); s.refresh.pop(form["token"], None); return self.reply(200)
        if (basic := self.headers.get("Authorization")): form["client_id"], secret = base64.b64decode(basic[6:]).decode().split(":")
        client = s.clients.get(form.get("client_id"), {})
        if client.get("client_secret") and (not basic or secret != "client%2Fsecret%2Bvalue"): return self.reply(401, {"error": "invalid_client"})
        if form["grant_type"] == "authorization_code":
            grant = s.codes.pop(form["code"], None)
            proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if not grant or proof != grant["code_challenge"] or form["redirect_uri"] != grant["redirect_uri"] or form["resource"] != s.url: return self.reply(400, {"error": "invalid_grant"})
            login = grant["login"]
        else:
            login = s.refresh.pop(form["refresh_token"], None)  # Each refresh token works once.
            if not login: return self.reply(400, {"error": "invalid_grant"})
        access, refresh = "access-" + secrets.token_hex(12), "refresh-" + secrets.token_hex(12)
        s.access[access] = login; s.refresh[refresh] = login
        self.reply(200, {"access_token": access, "token_type": "Bearer", "expires_in": s.lifetime, "refresh_token": refresh})

def serve_oauth(**options):
    s = ThreadingHTTPServer(("127.0.0.1", 0), OAuthHandler)
    s.daemon_threads, s.seen, s.called, s.ended, s.era, s.token, s.tools = True, [], [], 0, "modern", "", default_tools()
    s.clients, s.codes, s.access, s.refresh, s.logins, s.forms, s.registered = {}, {}, {}, {}, [], [], 0
    s.login, s.lifetime, s.methods, s.meta, s.resource, s.scope_error = "someone", 3600, ["none"], {}, "", False
    for k, v in options.items(): setattr(s, k, v)
    s.base = f"http://127.0.0.1:{s.server_port}"; s.url = s.base + "/mcp"
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s

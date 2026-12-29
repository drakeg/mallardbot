"""An MCP server with sign-in built from the official SDK, for the interoperability test. Usage: python sdk_oauth_server.py PORT"""
import secrets, sys, time
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, AuthorizationCode, construct_redirect_uri
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.shared.auth import OAuthToken

class Provider:
    def __init__(self): self.clients, self.codes, self.tokens = {}, {}, {}
    async def get_client(self, client_id): return self.clients.get(client_id)
    async def register_client(self, client): self.clients[client.client_id] = client
    async def authorize(self, client, params):
        code = secrets.token_urlsafe(24)
        self.codes[code] = AuthorizationCode(code=code, scopes=params.scopes or [], expires_at=time.time() + 60, client_id=client.client_id, code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri, redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly, resource=params.resource)
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state, iss=BASE)
    async def load_authorization_code(self, client, code): return self.codes.get(code)
    async def exchange_authorization_code(self, client, code):
        del self.codes[code.code]; token = secrets.token_urlsafe(24)
        self.tokens[token] = AccessToken(token=token, client_id=client.client_id, scopes=code.scopes, resource=code.resource)
        return OAuthToken(access_token=token, token_type="Bearer", scope=" ".join(code.scopes))
    async def load_refresh_token(self, client, token): return None
    async def load_access_token(self, token): return self.tokens.get(token)

BASE = f"http://127.0.0.1:{sys.argv[1]}"
app = MCPServer("SDK sign-in", auth_server_provider=Provider(), auth=AuthSettings(issuer_url=BASE, resource_server_url=BASE + "/mcp", required_scopes=["user"],
    validate_token_resource=True, client_registration_options=ClientRegistrationOptions(enabled=True)))

@app.tool()
def whoami() -> str:
    """Name the signed-in client"""
    return "client " + get_access_token().client_id

if __name__ == "__main__": app.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))

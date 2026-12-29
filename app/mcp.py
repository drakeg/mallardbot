"""MCP tool connections over Streamable HTTP.

An administrator adds each server and grants its tools to agents one at a time. Every call then
waits for the conversation owner. Two rules keep an approval meaningful:

- A grant stores a fingerprint of the tool definition and the server address. If either changes,
  the grant stops working until an administrator reviews it.
- A tool call stores the same fingerprint, so a request approved for one definition cannot run another.

Servers are only reached over HTTP. Starting local (stdio) servers would run commands on this host.
Both protocol generations are supported: 2026-07-28 and the earlier versions that begin with initialize.
"""
import asyncio
import base64
import hashlib
import json
import re
from dataclasses import dataclass
import httpx
from sqlalchemy import select
from . import oauth
from .connectors import target
from .db import AgentMcpTool, McpServer
from .security import decrypt
from .tools import ToolError

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
CLIENT = {"name": "MallardBot", "version": "0.6.0"}
LIST_TIMEOUT, CALL_TIMEOUT = 30, 60
MAX_BYTES = 2_000_000
MAX_TOOLS, MAX_PAGES = 200, 20
MAX_SCHEMA = 20_000
MAX_DESCRIPTION = 1024
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
RESERVED = {"host", "content-type", "content-length", "accept", "connection", "transfer-encoding", "cookie", "te", "upgrade"}

class RpcError(ToolError):
    """The server answered, but not with a result."""

def allowed_header(name):
    return bool(HEADER_NAME.fullmatch(name)) and name.lower() not in RESERVED and not name.lower().startswith("mcp-")

def encode_header(value):
    value = str(value).lower() if isinstance(value, bool) else str(value)
    plain = re.fullmatch(r"[\x20-\x7e]*", value) and value == value.strip() and not (value.startswith("=?base64?") and value.endswith("?="))
    return value if plain else f"=?base64?{base64.b64encode(value.encode('utf-8', 'replace')).decode()}?="

def mirrored(schema):
    """{header name: property path} for x-mcp-header annotations. Raises ValueError when one is not allowed."""
    found = {}
    def walk(node, path, reachable):
        if isinstance(node, list):
            for item in node: walk(item, path, False)
        if not isinstance(node, dict): return
        if "x-mcp-header" in node:
            name = node["x-mcp-header"]
            if not reachable or not path or not isinstance(name, str) or not HEADER_NAME.fullmatch(name) \
                    or node.get("type") not in ("string", "integer", "boolean") or name.lower() in {f.lower() for f in found}:
                raise ValueError
            found[name] = path
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                for name, child in value.items(): walk(child, (*path, name), reachable)
            elif key not in ("default", "const", "enum", "examples"):
                walk(value, path, False)
    walk(schema, (), True)
    return found

class Session:
    """One short conversation with a server, pinned to the address that was checked."""
    def __init__(self, server, protocol, user_id=None):
        self.server, self.user_id = server, user_id
        self.secret = json.loads(decrypt(server.encrypted_secret) or "{}")
        self.oauth = oauth.uses_oauth(server)
        self.header = "Authorization" if self.oauth else json.loads(server.config).get("header") or "Authorization"
        self.token = "" if self.oauth else self.secret.get("token", "")
        self.protocol, self.session, self.serial = protocol, "", 0

    async def __aenter__(self):
        if self.oauth: self.token = await oauth.access_token(self.server, self.user_id)
        self.parsed, self.host, ip = await target(self.secret["url"], "MCP server")
        self.address = self.parsed.copy_with(host=ip)
        self.client = httpx.AsyncClient(timeout=CALL_TIMEOUT, trust_env=False, follow_redirects=False)
        return self

    async def __aexit__(self, *_):
        await self.client.aclose()

    def clean(self, text):
        return text.replace(self.token, "[hidden]") if len(self.token) >= 8 else text

    async def post(self, body, extra=(), renewed=False):
        headers = {"Host": self.parsed.netloc.decode("ascii"), "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", "User-Agent": "MallardBot/0.6", **dict(extra)}
        if token := self.token:
            headers[self.header] = f"Bearer {token}" if self.header.lower() == "authorization" and " " not in token else token
        if self.protocol: headers["MCP-Protocol-Version"] = self.protocol
        if self.session: headers["Mcp-Session-Id"] = self.session
        request = self.client.build_request("POST", self.address, content=json.dumps(body).encode(), headers=headers, extensions={"sni_hostname": self.host})
        retry = False
        try:
            response = await self.client.send(request, stream=True)
            try:
                asked = oauth.challenge(response.headers) if self.oauth and response.status_code in (401, 403) else {}
                if self.oauth and response.status_code == 401:
                    # Refused before anything ran, so this one request can be sent again with a new token.
                    if renewed: raise oauth.SignInNeeded(oauth.sign_in_message(self.server))
                    self.token = await oauth.access_token(self.server, self.user_id, rejected=token)
                    retry = True
                elif asked.get("error") == "insufficient_scope":
                    oauth.want_scope(self.server, self.user_id, asked.get("scope", ""))
                    raise ToolError(f"{self.server.name} needs more access for this. Sign in to it again under Settings, Your connected accounts.")
                elif self.oauth and response.status_code == 403:
                    raise ToolError("Your account is not allowed to do this on the MCP server (HTTP 403).")
                elif response.status_code in (401, 403):
                    raise ToolError(f"The MCP server refused access (HTTP {response.status_code}). Check its saved token.")
                if response.status_code in (429, 502, 503, 504):
                    raise ToolError(f"The MCP server is unavailable (HTTP {response.status_code}). Try again later.")
                if not retry: return response, await self._message(response, body.get("id"))
            finally:
                await response.aclose()
            return await self.post(body, extra, renewed=True)
        except httpx.TimeoutException:
            raise TimeoutError
        except httpx.HTTPError:
            raise ToolError("Could not reach the MCP server, or it closed the connection")

    async def _message(self, response, wanted):
        """The JSON-RPC answer to request `wanted`, or None. Notifications before it are skipped."""
        stream = "text/event-stream" in response.headers.get("content-type", "")
        def matching(raw):
            try: message = json.loads(raw)
            except ValueError: return None
            answers = isinstance(message, dict) and ("result" in message or "error" in message)
            return message if answers and message.get("id") in (wanted, None) else None
        buffer, size, data = b"", 0, []
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > MAX_BYTES: raise ToolError("The MCP server's answer is too large")
            buffer += chunk
            if not stream: continue
            *lines, buffer = buffer.split(b"\n")
            for line in lines:
                line = line.rstrip(b"\r")
                if line.startswith(b"data:"): data.append(line[5:].removeprefix(b" "))
                elif not line and data:
                    if message := matching(b"\n".join(data)): return message
                    data = []
        if stream and buffer.startswith(b"data:"): data.append(buffer[5:].strip())
        return matching(b"\n".join(data) if stream else buffer)

    async def request(self, method, params, extra=()):
        self.serial += 1
        if self.protocol == MODERN:
            params = {**params, "_meta": {"io.modelcontextprotocol/protocolVersion": MODERN,
                "io.modelcontextprotocol/clientInfo": CLIENT, "io.modelcontextprotocol/clientCapabilities": {}}}
            extra = {"Mcp-Method": method, **({"Mcp-Name": encode_header(params["name"])} if "name" in params else {}), **dict(extra)}
        response, message = await self.post({"jsonrpc": "2.0", "id": self.serial, "method": method, "params": params}, extra)
        if message and "error" in message:
            error = message["error"] if isinstance(message["error"], dict) else {}
            raise RpcError("The MCP server reported an error: " + self.clean(str(error.get("message") or "no details"))[:300])
        if not response.is_success or not message or not isinstance(message["result"], dict):
            raise RpcError(f"That address did not answer like an MCP server (HTTP {response.status_code}). Check the URL.")
        if session := response.headers.get("mcp-session-id"): self.session = session
        return message["result"]

    async def initialize(self):
        self.protocol = ""
        result = await self.request("initialize", {"protocolVersion": LEGACY[0], "capabilities": {}, "clientInfo": CLIENT})
        if result.get("protocolVersion") not in LEGACY:
            raise ToolError("The MCP server uses a protocol version that MallardBot does not support")
        self.protocol = result["protocolVersion"]
        await self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def finish(self):
        """Tell an older server that its session is over. Failure does not matter."""
        if not self.session: return
        try:
            await self.client.delete(self.address, timeout=3, headers={"Host": self.parsed.netloc.decode("ascii"), "Mcp-Session-Id": self.session,
                "MCP-Protocol-Version": self.protocol}, extensions={"sni_hostname": self.host})
        except httpx.HTTPError: pass

def usable(tool):
    """(definition, "") or (None, reason)."""
    name = tool.get("name") if isinstance(tool, dict) else None
    if not isinstance(name, str) or not 1 <= len(name) <= 128 or not name.isprintable(): return None, "a tool without a usable name"
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict) or schema.get("type", "object") != "object": return None, f"{name}: unsupported input schema"
    if len(json.dumps(schema)) > MAX_SCHEMA: return None, f"{name}: input schema is too large"
    try: mirrored(schema)
    except (ValueError, RecursionError): return None, f"{name}: invalid header annotation"
    description = tool.get("description")
    return {"name": name, "description": description if isinstance(description, str) else "", "schema": {"type": "object", **schema}}, ""

async def list_tools(server, user_id=None):
    """(protocol, tools, skipped reasons). Tries the current protocol first, then the initialize handshake."""
    async def pages(session):
        found, cursor = [], None
        for _ in range(MAX_PAGES):
            result = await session.request("tools/list", {"cursor": cursor} if cursor else {})
            if not isinstance(result.get("tools"), list): raise RpcError("The MCP server did not return a tool list")
            found += result["tools"]
            cursor = result.get("nextCursor")
            if not cursor or len(found) > MAX_TOOLS: break
        return found
    try:
        async with asyncio.timeout(LIST_TIMEOUT), Session(server, MODERN, user_id) as session:
            try:
                found = await pages(session)
            except RpcError:
                await session.initialize()
                found = await pages(session)
                await session.finish()
            protocol = session.protocol
    except TimeoutError:
        raise ToolError(f"The MCP server did not answer within {LIST_TIMEOUT} seconds")
    tools, skipped = {}, []
    for item in found[:MAX_TOOLS]:
        tool, reason = usable(item)
        if tool and tool["name"] in tools: tool, reason = None, f"{tool['name']}: listed twice"
        if tool: tools[tool["name"]] = tool
        else: skipped.append(reason[:200])
    if len(found) > MAX_TOOLS: skipped.append(f"tools after the first {MAX_TOOLS}")
    return protocol, list(tools.values()), skipped

def result_text(result):
    parts = []
    for block in result.get("content") if isinstance(result.get("content"), list) else []:
        if not isinstance(block, dict): continue
        resource = block.get("resource") if isinstance(block.get("resource"), dict) else {}
        if block.get("type") == "text": parts.append(str(block.get("text", "")))
        elif block.get("type") == "resource_link": parts.append(f"[link: {block.get('uri')}]")
        elif isinstance(resource.get("text"), str): parts.append(resource["text"])
        else: parts.append(f"[{block.get('type', 'unknown')} content is not shown]")
    if not parts and "structuredContent" in result: parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(parts) or "The tool finished without any output"

async def call_tool(server, tool, arguments, user_id=None):
    """Send one call, exactly once. A failed call is never repeated, because it may have taken effect."""
    headers = {}
    if server.protocol == MODERN:
        for name, path in mirrored(tool["schema"]).items():
            value = arguments
            for key in path: value = value.get(key) if isinstance(value, dict) else None
            if value is not None: headers[f"Mcp-Param-{name}"] = encode_header(value)
    try:
        async with asyncio.timeout(CALL_TIMEOUT), Session(server, server.protocol, user_id) as session:
            if server.protocol != MODERN: await session.initialize()
            result = await session.request("tools/call", {"name": tool["name"], "arguments": arguments}, headers)
            await session.finish()
    except TimeoutError:
        raise ToolError(f"The MCP server did not answer within {CALL_TIMEOUT} seconds. The action may still have happened there.")
    if result.get("resultType") == "input_required":
        raise ToolError("The MCP server asked for more input before finishing. MallardBot does not support that yet.")
    text = session.clean(result_text(result))
    if result.get("isError"): raise ToolError(text)
    return text

# --- Grants ----------------------------------------------------------------

def catalog(server):
    return {t["name"]: t for t in json.loads(server.tools)}

def fingerprint(server, tool):
    return hashlib.sha256(json.dumps([server.identity, tool], sort_keys=True).encode()).hexdigest()

def exposed(server_id, name):
    """A function name every model server accepts, unique across servers."""
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    full = f"mcp{server_id}_{slug}"
    return full if slug == name and len(full) <= 60 else f"{full[:51]}_{hashlib.sha256(name.encode()).hexdigest()[:8]}"

@dataclass(frozen=True)
class McpTool:
    """Used by the runner like a built-in tool. The server's own claims about safety are ignored: it always asks."""
    name: str
    label: str
    binding: str
    server: McpServer
    definition: dict
    needs_approval = True

    def schema(self, choices=()):
        parameters = {"properties": {}, **{k: v for k, v in self.definition["schema"].items() if k != "$schema"}}
        return {"type": "function", "function": {"name": self.name, "parameters": parameters,
            "description": f"{self.definition['description'][:MAX_DESCRIPTION]}\n(From the MCP server {self.server.name}. The app asks the user to approve each call.)".strip()}}

    def validate(self, arguments):
        required = self.definition["schema"].get("required")
        return None if isinstance(required, list) and any(r not in arguments for r in required) else arguments

    async def run(self, user_id, arguments):
        return await call_tool(self.server, self.definition, arguments, user_id)

def granted(db, agent_id):
    result = {}
    for grant, server in db.execute(select(AgentMcpTool, McpServer).join(McpServer, McpServer.id == AgentMcpTool.server_id)
            .where(AgentMcpTool.agent_id == agent_id, McpServer.enabled == True).order_by(McpServer.id, AgentMcpTool.tool)):
        tool = catalog(server).get(grant.tool)
        if tool and fingerprint(server, tool) == grant.fingerprint:
            name = exposed(server.id, grant.tool)
            result[name] = McpTool(name, f"{server.name} › {grant.tool}", grant.fingerprint, server, tool)
    return result

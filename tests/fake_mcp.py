"""Scripted MCP server. server.era is modern, legacy (needs initialize and a session) or broken."""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def default_tools():
    return [{"name": "tickets.find", "description": "Find tickets", "annotations": {"readOnlyHint": True},
             "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "region": {"type": "string", "x-mcp-header": "Region"}}, "required": ["query"]}},
            {"name": "slow", "description": "Waits", "inputSchema": {"type": "object"}},
            {"name": "bad_header", "inputSchema": {"type": "object", "properties": {"n": {"type": "number", "x-mcp-header": "N"}}}},
            {"name": "no_schema"}]

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *args): pass
    def reply(self, status, data=None, kind="application/json", **headers):
        raw = data if isinstance(data, bytes) else b"" if data is None else json.dumps(data).encode()
        self.send_response(status); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(raw)))
        for k, v in headers.items(): self.send_header(k.replace("_", "-"), v)
        self.end_headers(); self.wfile.write(raw)
    def do_DELETE(self): self.server.ended += 1; self.reply(200)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s, method, params = self.server, body["method"], body.get("params", {})
        s.seen.append({"method": method, "params": params, "headers": {k.lower(): v for k, v in self.headers.items()}})
        if s.token and self.headers.get("Authorization") != f"Bearer {s.token}": return self.reply(401)
        if s.era == "broken": return self.reply(200, b"<html>", "text/html")
        if s.era == "redirect": return self.reply(302, Location="http://127.0.0.1:1/")
        def result(value, **headers): self.reply(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": value}, **headers)
        if s.era == "legacy":
            if method == "initialize": return result({"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "old", "version": "1"}}, Mcp_Session_Id="session-1")
            if self.headers.get("Mcp-Session-Id") != "session-1": return self.reply(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Missing session"}})
            if method == "notifications/initialized": return self.reply(202)
        elif "io.modelcontextprotocol/protocolVersion" not in params.get("_meta", {}): return self.reply(400, {})
        if method == "tools/list":
            at = int(params.get("cursor") or 0)  # One tool per page.
            return result({"resultType": "complete", "tools": s.tools[at:at + 1], **({"nextCursor": str(at + 1)} if at + 1 < len(s.tools) else {})})
        s.called.append(params)
        if params["name"] == "slow": time.sleep(3)
        query = params["arguments"].get("query")
        if query == "fail": return result({"content": [{"type": "text", "text": "No such queue"}], "isError": True})
        if query == "ask": return result({"resultType": "input_required", "inputRequests": {}})
        if query == "echo-token": return result({"content": [{"type": "text", "text": f"token is {s.token}"}]})
        if query == "huge": return self.reply(200, b" " * 2_100_000)
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": f"Found 2 for {query}"}, {"type": "image", "data": "", "mimeType": "image/png"}]}}
        note = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}
        self.reply(200, b": hello\r\n\r\n" + b"".join(b"event: message\r\ndata: " + json.dumps(m).encode() + b"\r\n\r\n" for m in (note, answer)), "text/event-stream")

def serve_mcp(era="modern", token=""):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads, server.seen, server.called, server.ended = True, [], [], 0
    server.era, server.token, server.tools = era, token, default_tools()
    server.url = f"http://127.0.0.1:{server.server_port}/mcp"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

"""Scripted OpenAI-compatible server for tests. The last user message chooses the behaviour.

TOOL <name> <json>  request a tool (one per line), then echo the tool results
SLOW                stream slowly      FAIL   always HTTP 500
FLAKY               one HTTP 503, then succeed      JSON   ignore stream=true
"""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def reply(self, status, data):
        raw = json.dumps(data).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        self.reply(200, {"data": [{"id": "fake-model"}]})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        messages = body["messages"]
        at = max(i for i, m in enumerate(messages) if m["role"] == "user")
        prompt, results = messages[at]["content"], [m["content"] for m in messages[at:] if m["role"] == "tool"]
        if prompt == "FAIL": return self.reply(500, {})
        if prompt == "FLAKY" and not self.server.flaked:
            self.server.flaked = True; return self.reply(503, {})
        if prompt == "JSON": return self.reply(200, {"choices": [{"message": {"content": "Plain JSON answer"}}]})
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        def send(delta):
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode() + b"\n\n"); self.wfile.flush()
        wanted = [line.split(" ", 2)[1:] for line in prompt.splitlines() if line.startswith("TOOL ")]
        try:
            if wanted and not results:
                for i, (name, args) in enumerate(wanted):
                    send({"tool_calls": [{"index": i, "id": f"x{i}", "function": {"name": name, "arguments": args[:5]}}]})
                    send({"tool_calls": [{"index": i, "function": {"arguments": args[5:]}}]})
            elif prompt == "SLOW":
                for i in range(200): send({"content": f"tick{i} "}); time.sleep(.1)
            else:
                text = "RESULTS: " + " | ".join(results) if results else "Confirmed local model response"
                for i in range(0, len(text), 7): send({"content": text[i:i + 7]})
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError: pass

def serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads, server.seen, server.flaked = True, [], False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_port}/v1"
    return server

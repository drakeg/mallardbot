"""Local webhook and mail servers that record what they are sent."""
import json, socketserver, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def webhook():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.seen.append({"path": self.path, "headers": dict(self.headers), "raw": raw, "body": json.loads(raw)})
            self.send_response(self.server.status)
            if self.server.status == 302: self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0"); self.end_headers()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads, server.seen, server.status = True, [], 200
    server.url = f"http://127.0.0.1:{server.server_port}/hook/secret-token"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

def mail():
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            say = lambda text: self.wfile.write(text.encode() + b"\r\n")
            say("220 test"); lines = []
            while line := self.rfile.readline():
                word = line.strip().upper()
                if word == b"DATA":
                    say("354 go")
                    while (line := self.rfile.readline()) != b".\r\n": lines.append(line)
                    self.server.seen.append(b"".join(lines).decode()); say("250 ok")
                elif word == b"QUIT": say("221 bye"); return
                else: say("250 ok")
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads, server.seen = True, []
    server.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

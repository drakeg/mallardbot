"""Local stand-ins for the Telegram Bot API and for Discord's REST API and gateway."""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from websockets.sync.server import serve

TELEGRAM_TOKEN, DISCORD_TOKEN = "123456:telegram-token-secret", "MTIzNDU2.abcdef.discord-token-secret"

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *args): pass
    def reply(self, status, data):
        raw = json.dumps(data).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers()
        try: self.wfile.write(raw)
        except OSError: pass
    def do_GET(self):
        if self.headers.get("Authorization") != f"Bot {DISCORD_TOKEN}": return self.reply(401, {})
        self.reply(200, {"url": self.server.gateway} if self.path == "/gateway/bot" else {"id": "900", "username": "duckbot"})
    def do_POST(self):
        s, body = self.server, json.loads(self.rfile.read(int(self.headers["Content-Length"])) or "{}")
        if self.path.startswith("/channels/"):
            if s.fail: s.fail -= 1; return self.reply(500, {})
            s.sent.append((self.path.split("/")[2], body)); return self.reply(200, {"id": "1"})
        _, token, method = self.path.split("/")
        if token != "bot" + TELEGRAM_TOKEN: return self.reply(401, {"ok": False})
        def ok(value): self.reply(200, {"ok": True, "result": value})
        if method == "getMe": return ok({"id": 1, "username": "duck_test_bot"})
        if method == "sendMessage":
            if s.fail: s.fail -= 1; return self.reply(500, {"ok": False})
            s.sent.append((body["chat_id"], body)); return ok({})
        s.updates = [u for u in s.updates if u["update_id"] >= body.get("offset", 0)]  # Asking for later ones forgets earlier ones.
        for _ in range(20):
            if s.updates: break
            time.sleep(.05)
        ok(s.updates)

def serve_chat():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    s.daemon_threads, s.sent, s.updates, s.fail, s.count, s.sockets, s.hellos, s.beats = True, [], [], 0, 100, [], [], 0
    s.url = f"http://127.0.0.1:{s.server_port}"
    def gateway(socket):
        socket.send(json.dumps({"op": 10, "d": {"heartbeat_interval": 300}}))
        for raw in socket:
            m = json.loads(raw)
            if m["op"] == 1: s.beats += 1; socket.send(json.dumps({"op": 11}))
            if m["op"] in (2, 6):
                s.hellos.append(m)
                if m["d"]["token"] != DISCORD_TOKEN: return socket.close(4004)
                s.sockets.append(socket)
                socket.send(json.dumps({"op": 0, "s": 1, "t": "READY", "d": {"session_id": "sess", "resume_gateway_url": s.gateway, "application": {"id": "777"}}} if m["op"] == 2 else {"op": 0, "s": 5, "t": "RESUMED", "d": {}}))
    ws = serve(gateway, "127.0.0.1", 0); s.gateway = f"ws://127.0.0.1:{ws.socket.getsockname()[1]}"
    for target in (ws.serve_forever, s.serve_forever): threading.Thread(target=target, daemon=True).start()
    def telegram(text, sender=55, chat=None, kind="private", update=None):
        s.count += 1
        s.updates.append({"update_id": update or s.count, "message": {"chat": {"id": chat or sender, "type": kind}, "from": {"id": sender, "username": f"tg{sender}"}, **({"text": text} if text else {"photo": []})}})
        return s.count
    def discord(text, sender="66", **extra):
        s.count += 1
        s.sockets[-1].send(json.dumps({"op": 0, "s": s.count, "t": "MESSAGE_CREATE", "d": {"id": str(s.count), "channel_id": "dm" + sender, "author": {"id": sender, "username": "dc" + sender}, "content": text, **extra}}))
    s.telegram, s.discord = telegram, discord
    return s

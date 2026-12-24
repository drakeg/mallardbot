"""Edge checks: trusted-proxy headers, public host and origin validation, and response security headers.

Forwarded headers are ignored unless the direct peer is listed in MALLARDBOT_TRUSTED_PROXIES,
because anyone who can reach the port could otherwise choose their own IP address or scheme.
"""
import ipaddress
import json
import os
from urllib.parse import urlsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

class BadRequest(Exception):
    pass

def parse_ip(value):
    ip = ipaddress.ip_address(value)
    return getattr(ip, "ipv4_mapped", None) or ip

def forwarded_ip(value):
    """One X-Forwarded-For entry; some proxies append a port."""
    value = value.strip()
    if value.startswith("["):
        value = value[1:].split("]")[0]
    elif value.count(":") == 1:
        value = value.split(":")[0]
    try:
        return parse_ip(value)
    except ValueError:
        raise BadRequest("Invalid X-Forwarded-For header")

def split_host(value, scheme):
    """Return (host, port) in lower case with the scheme's default port filled in."""
    try:
        parts = urlsplit("//" + value)
        if not parts.hostname or parts.username is not None or parts.path or parts.query or parts.fragment:
            raise ValueError
        return parts.hostname.rstrip("."), parts.port or DEFAULT_PORTS[scheme]
    except ValueError:
        raise BadRequest("Invalid host")

class EdgeConfig:
    def __init__(self, trusted="", public_url="", secure_cookie=False):
        self.trusted = []
        for item in filter(None, (x.strip() for x in trusted.split(","))):
            try:
                network = ipaddress.ip_network(item)
            except ValueError:
                raise ValueError(f"MALLARDBOT_TRUSTED_PROXIES: '{item}' is not an IP address or CIDR network")
            if network.prefixlen == 0:
                raise ValueError("MALLARDBOT_TRUSTED_PROXIES cannot trust every address. List only your proxy.")
            self.trusted.append(network)
        self.public = None
        if public_url:
            url = urlsplit(public_url.strip().rstrip("/"))
            if url.scheme not in DEFAULT_PORTS or url.path or url.query or url.fragment:
                raise ValueError("MALLARDBOT_PUBLIC_URL must look like https://ai.example.com, without a path")
            try:
                self.public = (url.scheme, *split_host(url.netloc, url.scheme))
            except BadRequest:
                raise ValueError("MALLARDBOT_PUBLIC_URL has an invalid host")
        self.secure_cookie = secure_cookie or bool(self.public and self.public[0] == "https")

    @classmethod
    def from_env(cls):
        return cls(os.getenv("MALLARDBOT_TRUSTED_PROXIES", ""), os.getenv("MALLARDBOT_PUBLIC_URL", ""), os.getenv("MALLARDBOT_SECURE_COOKIE", "0") == "1")

    def trusts(self, ip):
        return any(ip in n for n in self.trusted)

class EdgeMiddleware:
    def __init__(self, app, config):
        self.app, self.config, self.warned = app, config, False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {}
        for name, value in scope["headers"]:
            headers.setdefault(name.decode("latin-1").lower(), []).append(value.decode("latin-1"))
        scope = dict(scope)
        async def secured(message):
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message.get("headers", [])}
                extra = {"x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "same-origin", "content-security-policy": CSP}
                if scope["scheme"] == "https":
                    extra["strict-transport-security"] = "max-age=31536000"
                message = {**message, "headers": [*message.get("headers", []), *((k.encode(), v.encode()) for k, v in extra.items() if k.encode() not in present)]}
            await send(message)
        try:
            self.forwarded(scope, headers)
            if scope["path"] != "/healthz":  # Container health checks use a loopback host name.
                self.check_public(scope, headers)
        except BadRequest as exc:
            body = json.dumps({"detail": str(exc)}).encode()
            await secured({"type": "http.response.start", "status": 400, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            return await send({"type": "http.response.body", "body": body})
        await self.app(scope, receive, secured)

    def forwarded(self, scope, headers):
        try:
            peer = parse_ip((scope.get("client") or ("",))[0])
        except ValueError:
            return  # Unix socket or test client: there is no peer address to trust.
        chain, proto = headers.get("x-forwarded-for"), headers.get("x-forwarded-proto")
        if not self.config.trusts(peer):
            if (chain or proto) and not self.warned:
                self.warned = True
                print(f"Ignoring forwarded headers from {peer}. If that is your proxy, add it to MALLARDBOT_TRUSTED_PROXIES.", flush=True)
            return
        client = peer
        # Read from the right: each proxy appends the address it saw, so entries left of the first untrusted one can be forged.
        for entry in reversed(",".join(chain or []).split(",") if chain else []):
            client = forwarded_ip(entry)
            if not self.config.trusts(client):
                break
        scope["client"] = (str(client), 0)
        if proto:
            scheme = ",".join(proto).split(",")[-1].strip().lower()
            if scheme not in DEFAULT_PORTS:
                raise BadRequest("Invalid X-Forwarded-Proto header")
            scope["scheme"] = scheme

    def check_public(self, scope, headers):
        if not self.config.public:
            return
        scheme, *expected = self.config.public
        hosts = headers.get("host", [])
        if len(hosts) != 1 or list(split_host(hosts[0], scheme)) != expected:
            raise BadRequest("Unknown host. Open MallardBot at its configured public address, and have the proxy pass the original Host header.")
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            for origin in headers.get("origin", []):
                url = urlsplit(origin)
                if url.scheme != scheme or list(split_host(url.netloc, scheme)) != expected:
                    raise BadRequest("Request came from a different site")

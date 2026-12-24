"""Typed tool registry, per-user workspace files, and SSRF-resistant URL fetching.

Tools are denied by default: an administrator grants each one to an agent, and
tools marked needs_approval also require the chat owner to approve every call.
"""
import asyncio
import ipaddress
import os
import re
import secrets
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Awaitable, Callable
import httpx
from pydantic import BaseModel, ConfigDict, Field
from .db import DATA_DIR

MAX_FILE_BYTES = 1_000_000
MAX_WORKSPACE_BYTES = 50_000_000
MAX_WORKSPACE_FILES = 500
MAX_RESULT_CHARS = 20_000
MAX_FETCH_BYTES = 1_000_000
FETCH_TIMEOUT = 20
FETCH_PORTS = (80, 443)
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. \-]{0,99}")

class ToolError(Exception):
    """A failure that is safe to show to the user and the model."""

# --- Workspace files -------------------------------------------------------

def workspace(user_id: int):
    root = DATA_DIR / "workspaces" / str(int(user_id))
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()

def safe_path(user_id: int, path: str):
    parts = path.split("/")
    # A segment cannot start with a dot, so "..", hidden files and absolute paths never match.
    if len(parts) > 6 or not all(SEGMENT.fullmatch(p) for p in parts):
        raise ToolError("Invalid path. Use a relative path of letters, numbers, spaces, dots, dashes and underscores.")
    root = workspace(user_id)
    target = root.joinpath(*parts)
    if not target.resolve().is_relative_to(root) or target.is_symlink():
        raise ToolError("Path is outside your workspace")
    return target

def list_files(user_id: int):
    root = workspace(user_id)
    found = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(folder, name)
            if name.startswith(".") or os.path.islink(full):
                continue
            found.append({"path": os.path.relpath(full, root).replace(os.sep, "/"), "size": os.path.getsize(full)})
    return found

def read_file(user_id: int, path: str) -> str:
    target = safe_path(user_id, path)
    if not target.is_file():
        raise ToolError("File not found")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ToolError("File is too large to read")
    try:
        return target.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("Only UTF-8 text files can be read")

def write_file(user_id: int, path: str, content: str) -> int:
    target = safe_path(user_id, path)
    data = content.encode("utf-8", "replace")
    if len(data) > MAX_FILE_BYTES:
        raise ToolError("File is larger than the 1 MB limit")
    others = [f for f in list_files(user_id) if f["path"] != path]
    if len(others) >= MAX_WORKSPACE_FILES or sum(f["size"] for f in others) + len(data) > MAX_WORKSPACE_BYTES:
        raise ToolError("Workspace is full. Delete some files first.")
    temp = target.parent / f".tmp-{secrets.token_hex(8)}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(data)
        os.replace(temp, target)
    except OSError:
        temp.unlink(missing_ok=True) if target.parent.is_dir() else None
        raise ToolError("Could not write there. The path may conflict with an existing file or folder.")
    return len(data)

def delete_file(user_id: int, path: str):
    target = safe_path(user_id, path)
    if not target.is_file():
        raise ToolError("File not found")
    target.unlink()
    root, folder = workspace(user_id), target.parent
    while folder != root:
        try:
            folder.rmdir()
        except OSError:
            break
        folder = folder.parent

# --- URL fetching ----------------------------------------------------------

BLOCKED_V6 = [ipaddress.ip_network(n) for n in ("2002::/16", "2001::/23", "2001:db8::/32")]

def is_public(value: str) -> bool:
    ip = ipaddress.ip_address(value)
    if ip.version == 6:
        # Only ordinary global unicast; excludes mapped, NAT64, 6to4 and Teredo forms that can embed private IPv4.
        if ip not in ipaddress.ip_network("2000::/3") or any(ip in n for n in BLOCKED_V6):
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved

async def resolve(host: str, port: int):
    info = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [i[4][0] for i in info]

async def public_target(url: str):
    """Return (parsed URL, public IP). The caller connects to that exact IP, which defeats DNS rebinding."""
    try:
        parsed = httpx.URL(url)
        host = parsed.raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError, ValueError):
        raise ToolError("Invalid URL")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if parsed.scheme not in ("http", "https") or not host or parsed.userinfo or port not in FETCH_PORTS:
        raise ToolError("Only http(s) URLs on standard ports, without credentials, can be fetched")
    try:
        addresses = await resolve(host, port)
    except (OSError, UnicodeError):
        raise ToolError("Could not resolve that host")
    if not addresses or not all(is_public(a) for a in addresses):
        raise ToolError("Blocked: that address is not on the public internet")
    return parsed, addresses[0]

class TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}
    BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skipping = [], 0
    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP: self.skipping += 1
        elif tag in self.BREAK: self.out.append("\n")
    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping: self.skipping -= 1
    def handle_data(self, data):
        if not self.skipping: self.out.append(data)

def html_text(html: str) -> str:
    parser = TextExtractor()
    parser.feed(html)
    lines = (re.sub(r"\s+", " ", line).strip() for line in "".join(parser.out).splitlines())
    return "\n".join(line for line in lines if line)

async def fetch_url(url: str) -> str:
    try:
        async with asyncio.timeout(FETCH_TIMEOUT):
            original = None
            for _ in range(4):
                parsed, ip = await public_target(url)
                original = original or parsed.raw_host
                if parsed.raw_host != original:
                    # Approval covered one host. A new host needs its own approved call.
                    raise ToolError(f"Redirected to a different site: {url[:500]}. Request that URL separately if needed.")
                async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, trust_env=False, follow_redirects=False) as client:
                    request = client.build_request("GET", parsed.copy_with(host=ip),
                        headers={"Host": parsed.netloc.decode("ascii"), "User-Agent": "MallardBot/0.4", "Accept": "text/*, application/json"},
                        extensions={"sni_hostname": parsed.raw_host.decode("ascii")})
                    response = await client.send(request, stream=True)
                    try:
                        if response.is_redirect and response.headers.get("location"):
                            url = str(parsed.join(response.headers["location"]))
                            continue
                        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                        if not (kind.startswith("text/") or kind.endswith(("json", "xml"))):
                            raise ToolError(f"Unsupported content type: {kind[:80] or 'unknown'}")
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body += chunk
                            if len(body) >= MAX_FETCH_BYTES: break
                        try:
                            content = bytes(body[:MAX_FETCH_BYTES]).decode(response.encoding or "utf-8", "replace")
                        except LookupError:
                            content = bytes(body[:MAX_FETCH_BYTES]).decode("utf-8", "replace")
                        if kind == "text/html": content = html_text(content)
                        return f"HTTP {response.status_code}\n{content}"
                    finally:
                        await response.aclose()
            raise ToolError("Too many redirects")
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError, ValueError):
        raise ToolError("The page could not be fetched")

# --- Registry --------------------------------------------------------------

class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
class NoArgs(Args):
    pass
class PathArgs(Args):
    path: str = Field(min_length=1, max_length=300, description="Relative file path in the user's workspace")
class WriteArgs(PathArgs):
    content: str = Field(max_length=200_000, description="Complete new file content")
class UrlArgs(Args):
    url: str = Field(min_length=8, max_length=2000, description="Full public http(s) URL")

class HandoffArgs(Args):
    agent: str = Field(max_length=100, description="Name of the agent to hand the conversation to")
    task: str = Field(min_length=1, max_length=8000, description="What that agent should do")
    context: str = Field(default="", max_length=8000, description="Findings and constraints it needs to know")
class SendArgs(Args):
    connector: str = Field(max_length=80, description="Which configured destination to use")
    subject: str = Field(min_length=1, max_length=200, description="Short subject line")
    text: str = Field(min_length=1, max_length=8000, description="Message text")

async def _send(user_id, args):
    from .connectors import send_by_name
    return await send_by_name(args.connector, args.subject, args.text)
async def _time(user_id, args):
    return datetime.now(timezone.utc).strftime("%A %Y-%m-%d %H:%M UTC")
async def _list(user_id, args):
    return "\n".join(f"{f['path']} ({f['size']} bytes)" for f in list_files(user_id)) or "The workspace is empty"
async def _read(user_id, args):
    return read_file(user_id, args.path)
async def _write(user_id, args):
    return f"Saved {args.path} ({write_file(user_id, args.path, args.content)} bytes)"
async def _fetch(user_id, args):
    return await fetch_url(args.url)

@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    args: type[Args]
    needs_approval: bool
    run: Callable[[int, Args], Awaitable[str]] | None

    def schema(self, choices=()):
        """choices lists the allowed values of the first argument, for tools that pick a destination."""
        params = self.args.model_json_schema()
        if choices: next(iter(params["properties"].values()))["enum"] = list(choices)
        return {"type": "function", "function": {"name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": params.get("properties", {}), "required": params.get("required", [])}}}

# Not a checkbox: it exists for an agent once an administrator picks its handoff targets. The runner carries it out.
HAND_OFF = Tool("hand_off", "Hand off to another agent", "Pass this conversation to a more suitable agent, which then answers the user. Call it alone, with no other tool.", HandoffArgs, False, None)

REGISTRY = {t.name: t for t in (
    Tool("current_time", "Current time", "Get the current date and time in UTC.", NoArgs, False, _time),
    Tool("list_files", "List workspace files", "List files in the user's workspace.", NoArgs, False, _list),
    Tool("read_file", "Read workspace files", "Read a text file from the user's workspace.", PathArgs, False, _read),
    Tool("write_file", "Write workspace files", "Create or replace a text file in the user's workspace. The user must approve.", WriteArgs, True, _write),
    Tool("fetch_url", "Fetch web pages", "Fetch a public web page as text. The user must approve.", UrlArgs, True, _fetch),
    Tool("send_message", "Send messages", "Send a message to a destination the administrator configured. The user must approve.", SendArgs, True, _send),
)}

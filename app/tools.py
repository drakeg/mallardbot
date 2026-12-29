"""Typed tool registry, per-user workspace files, and SSRF-resistant URL fetching.

Tools are denied by default: an administrator grants each one to an agent, and
tools marked needs_approval also require the chat owner to approve every call.
"""
import asyncio
import base64
import ipaddress
import os
import re
import secrets
import shutil
import signal
import tempfile
from pathlib import Path
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Awaitable, Callable
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from .db import DATA_DIR

MAX_FILE_BYTES = 1_000_000
MAX_WORKSPACE_BYTES = 100_000_000
MAX_WORKSPACE_FILES = 5000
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

def visible_path(parts):
    # Hidden project files such as .github and .gitignore are useful, but Git
    # internals and temporary files are never exposed through ordinary tools.
    repo = len(parts) >= 4 and parts[0] == "repositories"
    return len(parts) <= (20 if repo else 6) and all(
        SEGMENT.fullmatch(p) or (repo and p.startswith(".") and
        p.lower() != ".git" and not p.startswith((".tmp-", ".clone-")) and SEGMENT.fullmatch(p[1:]))
        for p in parts
    )

def safe_path(user_id: int, path: str):
    parts = path.split("/")
    if not visible_path(parts):
        raise ToolError("Invalid path. Use a relative workspace path; Git metadata is private.")
    root = workspace(user_id)
    target = root.joinpath(*parts)
    if not target.resolve().is_relative_to(root) or any(root.joinpath(*parts[:i]).is_symlink() for i in range(1, len(parts)+1)):
        raise ToolError("Path is outside your workspace or is a symbolic link")
    return target

def list_files(user_id: int):
    root = workspace(user_id)
    found = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if visible_path((Path(folder)/d).relative_to(root).parts) and not (Path(folder)/d).is_symlink())
        for name in sorted(names):
            full = Path(folder)/name
            parts = full.relative_to(root).parts
            if not visible_path(parts) or full.is_symlink() or not full.is_file():
                continue
            found.append({"path": "/".join(parts), "size": full.stat().st_size})
    return found

def workspace_usage(root):
    count, size = 0, 0
    for folder, dirs, names in os.walk(root, followlinks=False):
        for name in names:
            if (Path(folder)/name).is_symlink(): continue
            try:
                stat = (Path(folder)/name).lstat()
            except FileNotFoundError:
                continue
            count += 1
            size += stat.st_size
    return count, size

def check_quota(root, extra_count=0, extra_size=0):
    count, size = workspace_usage(root)
    if count + extra_count > MAX_WORKSPACE_FILES or size + extra_size > MAX_WORKSPACE_BYTES:
        raise ToolError("Workspace capacity exceeded (including repository metadata). Remove unneeded files or repositories.")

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
    existing = target.stat().st_size if target.is_file() else 0
    check_quota(workspace(user_id), 0 if target.is_file() else 1, len(data) - existing)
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
                        headers={"Host": parsed.netloc.decode("ascii"), "User-Agent": "MallardBot/0.6", "Accept": "text/*, application/json"},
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

# --- GitHub repository actions ----------------------------------------------

GITHUB = "https://github.com"
GITHUB_REPO = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,99})/([A-Za-z0-9_][A-Za-z0-9_.-]{0,99})/?")
BRANCH = re.compile(r"(?!.*(\.\.|//|/\.|\.lock(/|$)))[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}(?<![./])")
CLONE_TIMEOUT = 90
GIT_TIMEOUT = 30
MAX_GIT_OUTPUT = 100_000
# Only HTTPS, no redirects, no hooks, no helpers. Repository contents cannot change these.
GIT_FLAGS = ("protocol.allow=never", "protocol.https.allow=always", "http.followRedirects=false", "core.hooksPath=/dev/null",
    "core.symlinks=false", "core.fileMode=false", "core.fsmonitor=false", "core.quotePath=false", "gc.auto=0", "maintenance.auto=false")
GIT_LOCKS = ("index.lock", "HEAD.lock", "shallow.lock", "packed-refs.lock")

def repo_location(url):
    match = GITHUB_REPO.fullmatch(url)
    if not match:
        raise ToolError("Use a GitHub HTTPS repository URL, without credentials or extra parameters.")
    owner, name = match.groups()
    if name.endswith(".git"):
        name = name[:-4]
    if not name or name in (".", "..") or name.lower() == ".git":
        raise ToolError("Invalid repository name")
    return f"{GITHUB}/{owner}/{name}.git", f"repositories/{owner.lower()}/{name.lower()}"

async def run_git(root, args, cwd, network=False, token="", timeout=GIT_TIMEOUT):
    """(exit code, output). Starts without any of the host's Git settings, keys or credentials."""
    git = shutil.which("git")
    if not git:
        raise ToolError("Git is not installed on the MallardBot server.")
    flags = list(GIT_FLAGS)
    env = {"PATH": os.defpath, "HOME": "/nonexistent", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "GIT_OPTIONAL_LOCKS": "0"}
    if network:
        _, ip = await public_target(GITHUB)
        flags.append(f"http.curloptResolve=github.com:443:{f'[{ip}]' if ':' in ip else ip}")
        if token:  # Through the environment, for this host only: never in the command line or the repository.
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{GITHUB}/.extraHeader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}
    process = await asyncio.create_subprocess_exec(git, *(x for f in flags for x in ("-c", f)), *args, env=env, cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    output = bytearray()
    async def collect():
        while chunk := await process.stdout.read(65536):
            output.extend(chunk[:MAX_GIT_OUTPUT - len(output)])
    reader = asyncio.create_task(collect())
    try:
        async with asyncio.timeout(timeout):
            while process.returncode is None:
                check_quota(root)
                try:
                    await asyncio.wait_for(process.wait(), timeout=.25)
                except TimeoutError:
                    continue
            await reader
        return process.returncode, output.decode("utf-8", "replace")
    except TimeoutError:
        raise ToolError("Git timed out.")
    finally:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
            # Our own process held these, and it is gone.
            for name in GIT_LOCKS: (Path(cwd) / ".git" / name).unlink(missing_ok=True)
        reader.cancel()

async def with_access(user_id, attempt):
    """Try without credentials, then with the person's GitHub token. attempt(token) returns an exit code."""
    from .github import token
    code = await attempt("")
    if code and (own := token(user_id)): code = await attempt(own)
    return code

async def clone_repository(user_id, url):
    canonical, relative = repo_location(url)
    root = workspace(user_id)
    target = safe_path(user_id, relative)
    if target.exists():
        raise ToolError(f"{relative} already exists. Nothing was overwritten.")
    check_quota(root)
    stage = Path(tempfile.mkdtemp(prefix=".clone-", dir=root))
    async def attempt(token):
        shutil.rmtree(stage / "repo", ignore_errors=True)
        return (await run_git(root, ["clone", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules", "--template=",
            "--", canonical, str(stage / "repo")], stage, network=True, token=token, timeout=CLONE_TIMEOUT))[0]
    try:
        if await with_access(user_id, attempt):
            raise ToolError("Git clone failed. Check that the repository exists and is reachable. For a private one, connect a GitHub token with access to it under Settings.")
        check_quota(root)
        if not (stage / "repo" / ".git").is_dir():
            raise ToolError("Git did not create a repository.")
        target = safe_path(user_id, relative)
        if target.exists():
            raise ToolError(f"{relative} already exists. Nothing was overwritten.")
        target.parent.mkdir(parents=True, exist_ok=True)
        # Atomic publish on the same volume, after successful clone only.
        os.rename(stage / "repo", target)
        return f"Cloned {canonical} into {relative}. Use list_files and read_file to inspect it. Shallow clone of the default branch; no submodules or code execution."
    except OSError:
        raise ToolError("Could not clone into the workspace.")
    finally:
        shutil.rmtree(stage, ignore_errors=True)

def repository(user_id, path):
    """(folder, GitHub address) of a cloned repository. The address comes from the folder name, never from files in it."""
    parts = path.rstrip("/").split("/")
    if len(parts) != 3 or parts[0] != "repositories":
        raise ToolError("Use the exact repositories/owner/repo folder.")
    target = safe_path(user_id, "/".join(parts))
    if (target / ".git").is_symlink() or not (target / ".git").is_dir():
        raise ToolError("Managed repository not found.")
    return target, f"{GITHUB}/{parts[1]}/{parts[2]}.git"

async def local_git(user_id, target, *args, ok=(0,)):
    """Output of a command that stays on this server."""
    code, output = await run_git(workspace(user_id), ["--git-dir", str(target / ".git"), "--work-tree", str(target), *args], target)
    if code not in ok:
        raise ToolError("Git could not read this repository.")
    return output

def branch_name(value):
    if not BRANCH.fullmatch(value) or value == "HEAD":
        raise ToolError("Invalid branch name")
    return value

async def has_branch(user_id, target, name):
    code, _ = await run_git(workspace(user_id), ["--git-dir", str(target / ".git"), "show-ref", "--verify", "--quiet", f"refs/heads/{name}"], target)
    return code == 0

async def git_status(user_id, path):
    target, _ = repository(user_id, path)
    changes = await local_git(user_id, target, "status", "--porcelain=v1", "--untracked-files=all")
    branch = (await local_git(user_id, target, "symbolic-ref", "--quiet", "--short", "HEAD", ok=(0, 1))).strip() or "none (detached)"
    commit = (await local_git(user_id, target, "log", "-1", "--format=%h %ad %an: %s", "--date=short")).strip()
    return f"Branch: {branch}\nLast commit: {commit}\n" + (f"Changes (M modified, D deleted, ?? new):\n{changes}" if changes.strip() else "No local changes.")

async def git_diff(user_id, path, against="", file=""):
    target, _ = repository(user_id, path)
    if file: safe_path(user_id, f"{path.rstrip('/')}/{file}")
    base = "HEAD"
    if against:
        if not await has_branch(user_id, target, branch_name(against)):
            raise ToolError(f"There is no local branch {against}. Switch to it once with git_switch to download it.")
        base = f"refs/heads/{against}"
    only = ["--", f":(literal){file}"] if file else ["--"]
    diff = await local_git(user_id, target, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--stat", "--patch", base, *only)
    new = await local_git(user_id, target, "ls-files", "--others", "--exclude-standard", *only)
    return (diff.strip("\n") or "No differences in tracked files.") + (f"\n\nNew files, not in the diff:\n{new}" if new.strip() else "")

async def remote_branches(user_id, target, address):
    found = []
    async def attempt(token):
        code, output = await run_git(workspace(user_id), ["ls-remote", "--heads", "--", address], target, network=True, token=token)
        found[:] = [line.split("refs/heads/", 1)[1] for line in output.splitlines() if "refs/heads/" in line]
        return code
    if await with_access(user_id, attempt):
        raise ToolError("Could not reach the repository on GitHub. A private one needs your GitHub token, under Settings.")
    return found

async def git_branches(user_id, path):
    target, address = repository(user_id, path)
    local = (await local_git(user_id, target, "for-each-ref", "--format=%(refname:lstrip=2)%(if)%(HEAD)%(then) (current)%(end)", "refs/heads")).strip()
    try: remote = "\n".join((await remote_branches(user_id, target, address))[:300]) or "none"
    except ToolError as exc: remote = str(exc)
    return f"In the workspace:\n{local}\n\nOn GitHub:\n{remote}"

async def git_switch(user_id, path, branch, create=False):
    target, address = repository(user_id, path)
    exists = await has_branch(user_id, target, branch_name(branch))
    args = ["switch", "--quiet", "--no-guess", branch]
    if create:
        if exists: raise ToolError(f"The branch {branch} already exists")
        args = ["switch", "--quiet", "--no-track", "-c", branch]
    elif not exists:
        if branch not in await remote_branches(user_id, target, address): raise ToolError(f"There is no branch {branch} on GitHub. Set create to start a new local one.")
        async def attempt(token):
            return (await run_git(workspace(user_id), ["--git-dir", str(target / ".git"), "fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                "--", address, f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], target, network=True, token=token, timeout=CLONE_TIMEOUT))[0]
        if await with_access(user_id, attempt): raise ToolError("Could not download that branch from GitHub.")
        args = ["switch", "--quiet", "--no-track", "-c", branch, f"refs/remotes/origin/{branch}"]
    code, _ = await run_git(workspace(user_id), ["--git-dir", str(target / ".git"), "--work-tree", str(target), *args], target)
    if code: raise ToolError("Git did not switch, usually because local changes would be lost. Review them with git_diff.")
    return f"{path} is now on {'the new local ' if create else ''}branch {branch}. GitHub was not changed."

def remove_repository(user_id, path):
    target, _ = repository(user_id, path)
    shutil.rmtree(target)
    return f"Removed {path} and its local changes. The remote repository was not changed."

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

class CloneArgs(Args):
    url: str = Field(min_length=8, max_length=300, description="GitHub HTTPS repository URL, for example https://github.com/owner/repo")
class RepoArgs(Args):
    path: str = Field(min_length=1, max_length=300, description="Cloned repository folder: repositories/owner/repo")
class DiffArgs(RepoArgs):
    against: str = Field(default="", max_length=200, description="Local branch to compare with. Leave empty to compare with the last commit")
    file: str = Field(default="", max_length=300, description="Limit to this file or folder inside the repository")
class SwitchArgs(RepoArgs):
    branch: str = Field(min_length=1, max_length=200, description="Branch to work on")
    create: bool = Field(default=False, description="true starts a new local branch from the current one")

class HandoffArgs(Args):
    agent: str = Field(max_length=100, description="Name of the agent to hand the conversation to")
    task: str = Field(min_length=1, max_length=8000, description="What that agent should do")
    context: str = Field(default="", max_length=8000, description="Findings and constraints it needs to know")
class RememberArgs(Args):
    note: str = Field(min_length=1, max_length=1000, description="One short fact or preference the user wants kept, in plain words")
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

async def _clone(user_id, args):
    return await clone_repository(user_id, args.url)

async def _git_status(user_id, args):
    return await git_status(user_id, args.path)
async def _git_diff(user_id, args):
    return await git_diff(user_id, args.path, args.against, args.file)
async def _git_branches(user_id, args):
    return await git_branches(user_id, args.path)
async def _git_switch(user_id, args):
    return await git_switch(user_id, args.path, args.branch, args.create)

async def _remove_repo(user_id, args):
    return remove_repository(user_id, args.path)

@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    args: type[Args]
    needs_approval: bool
    run: Callable[[int, Args], Awaitable[str]] | None

    def validate(self, arguments):
        try:
            return self.args.model_validate(arguments)
        except ValidationError:
            return None

    def schema(self, choices=()):
        """choices lists the allowed values of the first argument, for tools that pick a destination."""
        params = self.args.model_json_schema()
        if choices: next(iter(params["properties"].values()))["enum"] = list(choices)
        return {"type": "function", "function": {"name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": params.get("properties", {}), "required": params.get("required", [])}}}

# Not a checkbox: it exists for an agent once an administrator picks its handoff targets. The runner carries it out.
HAND_OFF = Tool("hand_off", "Hand off to another agent", "Pass this conversation to a more suitable agent, which then answers the user. Call it alone, with no other tool.", HandoffArgs, False, None)

# The runner carries this one out too, because memory belongs to one user and one agent.
REMEMBER = Tool("remember", "Save to memory", "Add one lasting fact or preference to the user's memory for this agent. Use it when the user asks you to remember something. The user must approve. Never save secrets.", RememberArgs, True, None)

# Explicit allowlist: new tools are never automatically covered.
WORKSPACE_AUTO_TOOLS = frozenset({"git_clone", "write_file"})

REGISTRY = {t.name: t for t in (
    Tool("current_time", "Current time", "Get the current date and time in UTC.", NoArgs, False, _time),
    Tool("list_files", "List workspace files", "List files in the user's workspace. No additional approval is needed.", NoArgs, False, _list),
    Tool("read_file", "Read workspace files", "Read a text file from the user's workspace. No additional approval is needed.", PathArgs, False, _read),
    Tool("write_file", "Write workspace files", "Create or replace a text file in the user's workspace. Call the tool; the app handles any required approval.", WriteArgs, True, _write),
    Tool("fetch_url", "Fetch web pages", "Fetch a public web page as text. The user must approve.", UrlArgs, True, _fetch),
    Tool("git_clone", "Clone GitHub repositories", "Actually clone a GitHub repository into the user workspace. Private repositories work when the user has connected GitHub. The app handles any required approval. Use this when asked to clone, not just describe a command.", CloneArgs, True, _clone),
    Tool("git_status", "Show repository status", "Show a cloned repository's branch, last commit and changed files. No additional approval is needed.", RepoArgs, False, _git_status),
    Tool("git_diff", "Show repository changes", "Show the changes in a cloned repository since its last commit, or compared with another local branch. No additional approval is needed.", DiffArgs, False, _git_diff),
    Tool("git_branches", "List repository branches", "List a cloned repository's branches, in the workspace and on GitHub. No additional approval is needed.", RepoArgs, False, _git_branches),
    Tool("git_switch", "Switch repository branches", "Switch a cloned repository to another branch, downloading it if needed, or start a new local branch. The app handles the required approval. Never changes GitHub.", SwitchArgs, True, _git_switch),
    Tool("git_remove", "Remove cloned repositories", "Delete a local cloned repository and all local changes. Requires approval. Does not modify GitHub.", PathArgs, True, _remove_repo),
    Tool("send_message", "Send messages", "Send a message to a destination the administrator configured. The user must approve.", SendArgs, True, _send),
    REMEMBER,
)}

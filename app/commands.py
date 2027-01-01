"""Allowlisted commands for agents. Off until an administrator turns them on and lists what may run.

The app never executes them. It sends a copy of the files to the command runner, a separate container
with no network and no access to MallardBot's data (app/sandbox.py). Changes made there are discarded.
"""
import asyncio
import hashlib
import io
import json
import os
import re
import shlex
import stat
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from sqlalchemy import delete, select, update
from .db import SessionLocal, CommandRun, Setting, now
from .sandbox import MTIME
from .tools import CONTEXT, MAX_WORKSPACE_BYTES, Prepared, ToolError, repository, workspace

SOCKET = os.getenv("MALLARDBOT_RUNNER_SOCKET", "")
PROGRAM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,60}")
SHELL_WORDS = re.compile(r"[|&;<>]+")
MAX_ALLOWED = 50
TIMEOUTS = (5, 600)
MAX_OUTPUT = 100_000
SHOWN_START, SHOWN_END = 4000, 13_000
QUEUE_TIMEOUT = 300
KEEP = 1000
ESCAPES = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-Z\\-_])")
UNREACHABLE = "The command runner is not running. An administrator can start it with docker compose up -d."

@dataclass(frozen=True)
class Config:
    enabled: bool
    allowed: tuple
    timeout: int

def config(db):
    saved = {r.key: r.value for r in db.scalars(select(Setting).where(Setting.key.in_(("commands_enabled", "commands_allowed", "commands_timeout"))))}
    return Config(saved.get("commands_enabled") == "1", tuple(json.loads(saved.get("commands_allowed", "[]"))), int(saved.get("commands_timeout", 60)))

def save(db, enabled, allowed, timeout):
    for key, value in (("commands_enabled", "1" if enabled else "0"), ("commands_allowed", json.dumps(allowed)), ("commands_timeout", str(timeout))):
        row = db.get(Setting, key)
        if row: row.value = value
        else: db.add(Setting(key=key, value=value))

def split(command):
    """A command as its separate words. There is no shell, so shell syntax is refused instead of being passed on as text."""
    if re.search(r"[\x00-\x1f\x7f]", command): raise ToolError("Write the command on one line.")
    try: words = shlex.split(command)
    except ValueError: raise ToolError("The quotes in this command do not match.")
    if not words: raise ToolError("The command is empty.")
    raw = shlex.shlex(command, posix=False, punctuation_chars="|&;<>"); raw.whitespace_split = True; raw.commenters = ""
    if any(SHELL_WORDS.fullmatch(w) for w in raw): raise ToolError("Run one command at a time. Pipes, redirects and && are not available.")
    if not PROGRAM.fullmatch(words[0]): raise ToolError("Start with a program name, without a path or variables.")
    return words

def clean_allowed(lines):
    """The administrator's list: one program per line, optionally with the first arguments it must have."""
    result = []
    for line in lines:
        if line.strip() and (entry := shlex.join(split(line.strip()))) not in result: result.append(entry)
    if len(result) > MAX_ALLOWED: raise ToolError(f"List at most {MAX_ALLOWED} commands.")
    return result

def allowed(words, entries):
    return any(words[:len(start)] == start for start in map(shlex.split, entries))

def pack(folder, skip=(), out=None):
    """(digest, files, bytes) of everything a command will see, writing it to out as a tar. Git metadata and links stay behind."""
    digest, count, size = hashlib.sha256(), 0, 0
    with tarfile.open(fileobj=out or io.BytesIO(), mode="w|", format=tarfile.PAX_FORMAT) if out else _nothing() as tar:
        for where, dirs, names in os.walk(folder, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d.lower() != ".git" and not d.startswith(".clone-") and not (Path(where) == Path(folder) and d in skip) and not (Path(where) / d).is_symlink())
            for name in sorted(names):
                full = Path(where) / name
                if name.startswith(".tmp-") or name == ".git": continue
                try: fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                except OSError: continue
                with os.fdopen(fd, "rb") as file:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode): continue
                    data = file.read(MAX_WORKSPACE_BYTES + 1)
                relative, runs = full.relative_to(folder).as_posix(), bool(info.st_mode & 0o100)
                count, size = count + 1, size + len(data)
                if size > MAX_WORKSPACE_BYTES: raise ToolError("There are too many files to copy for a command.")
                digest.update(repr((relative, runs, len(data))).encode("utf-8", "surrogateescape") + hashlib.sha256(data).digest())
                if tar:
                    entry = tarfile.TarInfo(relative); entry.size, entry.mtime, entry.mode = len(data), MTIME, 0o755 if runs else 0o644
                    tar.addfile(entry, io.BytesIO(data))
    return digest.hexdigest(), count, size

class _nothing:
    def __enter__(self): return None
    def __exit__(self, *args): return False

def source(user_id, path):
    """(folder, entries to leave out). An empty path means the person's own files, without the cloned repositories."""
    if path: return repository(user_id, path)[0], ()
    return workspace(user_id), ("repositories",)

async def prepare(user_id, args):
    with SessionLocal() as db: cfg = config(db)
    if not cfg.enabled: raise ToolError("An administrator has turned commands off.")
    words = split(args.command)
    if not allowed(words, cfg.allowed): raise ToolError(f"This command is not on the administrator's list. Allowed: {', '.join(cfg.allowed)}")
    folder, skip = source(user_id, args.path)
    digest, count, size = await asyncio.to_thread(pack, folder, skip)
    return Prepared(f"{shlex.join(words)}\n\nFiles: a copy of {count:,} files ({size:,} bytes) from {args.path or 'your workspace, without repositories'}\nTime limit: {cfg.timeout} seconds\nNetwork: none\nChanges to files: discarded",
        {"words": words, "digest": digest, "timeout": cfg.timeout})

async def connect():
    if not SOCKET: raise ToolError(UNREACHABLE)
    try: return await asyncio.wait_for(asyncio.open_unix_connection(SOCKET, limit=1_000_000), 5)
    except (OSError, TimeoutError): raise ToolError(UNREACHABLE)

async def available():
    try:
        reader, writer = await connect()
        try:
            writer.write(b'{"ping": true}\n')
            return json.loads(await asyncio.wait_for(reader.readline(), 5)).get("type") == "ready"
        finally: writer.close()
    except (ToolError, OSError, ValueError, TimeoutError): return False

def tidy(text):
    """Output as a terminal would leave it: no colour codes, and a progress bar shows only its last state."""
    text = ESCAPES.sub("", text).replace("\r\n", "\n")
    return "".join(c for c in "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n")) if c >= " " or c in "\n\t")

def shorten(text):
    text = tidy(text).strip("\n")
    if len(text) <= SHOWN_START + SHOWN_END: return text
    return f"{text[:SHOWN_START]}\n\n[{len(text) - SHOWN_START - SHOWN_END:,} characters left out]\n\n{text[-SHOWN_END:]}"

def _record(run_id, **values):
    with SessionLocal() as db:
        db.execute(update(CommandRun).where(CommandRun.id == run_id).values(**values)); db.commit()

async def run(user_id, args, prepared):
    context, p = CONTEXT.get(), prepared.data
    with SessionLocal() as db:
        row = CommandRun(user_id=user_id, chat_id=context.chat_id if context else None, agent_name=context.agent_name if context else "", command=shlex.join(p["words"]), path=args.path)
        db.add(row); db.flush()
        oldest = db.scalar(select(CommandRun.id).order_by(CommandRun.id.desc()).offset(KEEP).limit(1))
        if oldest: db.execute(delete(CommandRun).where(CommandRun.id <= oldest))
        db.commit(); run_id = row.id
    started, final = now(), {"status": "failed"}
    try:
        end, output = await _exchange(user_id, args, p, context.report if context else lambda text: None)
        final = {"status": "timeout" if end["reason"] == "timeout" else "finished", "exit_code": end["code"]}
    except asyncio.CancelledError:
        final = {"status": "stopped"}
        raise
    finally:
        _record(run_id, seconds=(now() - started).total_seconds(), **final)
    code, changes = end["code"], end["changes"]
    if end["reason"] == "timeout": head = f"Stopped: it reached the time limit of {p['timeout']} seconds."
    elif code == -9: head = f"The command was ended after {end['seconds']} seconds, most likely because it ran out of memory."
    elif code < 0: head = f"The command crashed (signal {-code}) after {end['seconds']} seconds."
    else: head = f"Exit code {code} after {end['seconds']} seconds."
    if changes["total"]: head += f"\nFiles it created or changed, in the discarded copy only: {', '.join(tidy(f) for f in changes['files'][:20])}" + (f" and {changes['total'] - 20} more" if changes["total"] > 20 else "")
    if end["dropped"]: output += f"\n[{end['dropped']:,} more bytes of output were not kept]"
    return f"{head}\n\nOutput:\n{shorten(output) or '(none)'}"

async def _exchange(user_id, args, p, report):
    folder, skip = source(user_id, args.path)
    with tempfile.TemporaryFile() as tar:
        digest, _, _ = await asyncio.to_thread(pack, folder, skip, tar)
        if digest != p["digest"]: raise ToolError("Nothing was run: the files changed after you were asked. Request it again.")
        size = tar.tell(); tar.seek(0)
        reader, writer = await connect()
        output = []
        try:
            writer.write(json.dumps({"argv": p["words"], "size": size, "timeout": p["timeout"], "output": MAX_OUTPUT}).encode() + b"\n")
            wait = QUEUE_TIMEOUT
            while True:
                try: line = await asyncio.wait_for(reader.readline(), wait)
                except TimeoutError: raise ToolError("The command runner was busy for too long. Try again later." if wait == QUEUE_TIMEOUT else "The command runner stopped answering.")
                if not line: raise ToolError("The command runner stopped before the command finished. It may have run out of memory.")
                event = json.loads(line)
                if event["type"] == "queued": report("Waiting for another command to finish…\n")
                elif event["type"] == "start":
                    wait = p["timeout"] + 60
                    try:
                        while data := tar.read(65536): writer.write(data); await writer.drain()
                    except ConnectionError: pass  # The answer says why.
                elif event["type"] == "out": output.append(event["text"]); report(event["text"])
                elif event["type"] == "end": return event, "".join(output)
        except (OSError, ValueError, KeyError): raise ToolError("Lost contact with the command runner.")
        finally: writer.close()

def recover():
    with SessionLocal() as db:
        db.execute(update(CommandRun).where(CommandRun.status == "running").values(status="interrupted")); db.commit()

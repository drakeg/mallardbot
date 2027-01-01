"""Command runner: executes one command at a time, away from MallardBot's data.

It runs in its own container with no network, no MallardBot files or keys, a read-only system and
resource limits (see compose.yaml). It uses the standard library only and imports nothing from the app.
The app checks the allowlist and the approval; this side contains whatever the command does.

Protocol, over a Unix socket: the app sends one JSON line. The runner answers with JSON lines:
queued (another command is running), start (now send exactly `size` bytes of tar), out, end.
Closing the connection stops the command.
"""
import asyncio
import codecs
import json
import os
import resource
import shutil
import signal
import sys
import tarfile
import time
from pathlib import Path

SOCKET = os.getenv("MALLARDBOT_RUNNER_SOCKET", "/run/runner/commands.sock")
WORK = Path(os.getenv("MALLARDBOT_RUNNER_WORK", "/work"))
SCRATCH = ("/tmp", "/dev/shm")
UIDS = (20_000, 29_999)  # A different account for each command, so nothing left behind is readable by the next.
MAX_SIZE, MAX_TIMEOUT, MAX_OUTPUT = 200_000_000, 900, 1_000_000
MTIME = 1_000_000_000  # The app gives every file this time, so a different one means the command wrote it.
SHOWN_CHANGES = 50

def child(name, argv):
    """Runs as the command's own account: unpack the files, set limits, then become the command."""
    if name == "changes":
        found, total = [], 0
        for folder, dirs, files in os.walk("."):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for file in sorted(files):
                path = os.path.join(folder, file)
                try: changed = int(os.lstat(path).st_mtime) != MTIME
                except OSError: continue
                if changed:
                    total += 1
                    if len(found) < SHOWN_CHANGES: found.append(path[2:202])
        print(json.dumps({"files": found, "total": total}))
        return
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar: tar.extractall(".", filter="data")
    null = os.open(os.devnull, os.O_RDONLY); os.dup2(null, 0)
    timeout = int(name)
    limits = {"RLIMIT_CPU": timeout * 4, "RLIMIT_CORE": 0, "RLIMIT_FSIZE": 100_000_000, "RLIMIT_NOFILE": 1024}
    for key, value in limits.items():
        kind = getattr(resource, key); hard = resource.getrlimit(kind)[1]
        value = value if hard == resource.RLIM_INFINITY else min(value, hard)
        resource.setrlimit(kind, (value, value))
    try: Path("/proc/self/oom_score_adj").write_text("1000")  # Out of memory ends the command, not the runner.
    except OSError: pass
    try: os.execvp(argv[0], argv)
    except OSError as exc:
        print(f"{argv[0]}: {'not installed in the command runner' if isinstance(exc, FileNotFoundError) else 'could not be started'}", flush=True)
        os._exit(127)

def owned(uid):
    """Live processes of one account."""
    for entry in os.listdir("/proc"):
        if not entry.isdigit(): continue
        try: status = dict(line.split(":\t", 1) for line in Path(f"/proc/{entry}/status").read_text().splitlines() if ":\t" in line)
        except OSError: continue
        if status["Uid"].split()[0] == str(uid) and not status["State"].startswith(("Z", "X")): yield int(entry)

class Runner:
    def __init__(self, unprivileged=False):
        self.unprivileged, self.turn, self.uid = unprivileged, asyncio.Lock(), UIDS[0]

    async def spawn(self, folder, *args, **pipes):
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(WORK / "home"), "TMPDIR": "/tmp", "LANG": "C.UTF-8", "TERM": "dumb", "NO_COLOR": "1", "CI": "1", "PYTHONUNBUFFERED": "1"}
        if self.unprivileged: env["PATH"] = os.environ["PATH"]
        who = {} if self.unprivileged else {"user": self.uid, "group": self.uid, "extra_groups": []}
        return await asyncio.create_subprocess_exec(sys.executable, "-I", os.path.abspath(__file__), *args, cwd=folder, env=env, start_new_session=True, **who, **pipes)

    async def kill(self, process):
        """End the command and everything it started, including processes that left its group."""
        try: os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError): pass
        if not self.unprivileged:
            for _ in range(200):
                left = list(owned(self.uid))
                if not left: break
                for pid in left:
                    try: os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                await asyncio.sleep(.01)
            else: os._exit(1)  # The container restarts, which ends them all.
        await process.wait()

    def clean(self):
        folders = [WORK] if self.unprivileged else [WORK, *map(Path, SCRATCH)]
        for folder in folders:
            for entry in folder.iterdir() if folder.is_dir() else ():
                if entry.is_dir() and not entry.is_symlink(): shutil.rmtree(entry, ignore_errors=True)
                else: entry.unlink(missing_ok=True)

    async def run(self, request, reader, say):
        self.uid = UIDS[0] if self.uid >= UIDS[1] else self.uid + 1
        self.clean()
        folder = WORK / "job"
        for made in (folder, WORK / "home"):
            made.mkdir(mode=0o700)
            if not self.unprivileged: os.chown(made, self.uid, self.uid)
        pipe, started = asyncio.subprocess.PIPE, time.monotonic()
        await say(type="start")
        process = await self.spawn(folder, str(request["timeout"]), *request["argv"], stdin=pipe, stdout=pipe, stderr=asyncio.subprocess.STDOUT)
        sent = dropped = 0
        async def feed():
            left = request["size"]
            while left:
                data = await reader.read(min(left, 65536))
                if not data: raise ConnectionResetError
                left -= len(data)
                try: process.stdin.write(data); await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError): process.stdin.close(); break
            process.stdin.close()
        async def relay():
            nonlocal sent, dropped
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while data := await process.stdout.read(16384):
                keep = data[:request["output"] - sent]
                sent += len(keep); dropped += len(data) - len(keep)
                if text := decoder.decode(keep): await say(type="out", text=text)
                await asyncio.sleep(.1 if keep else 0)
        async def hang_up():
            await feed_task
            while await reader.read(1024): pass
            raise ConnectionResetError
        feed_task, out_task, ended = asyncio.create_task(feed()), asyncio.create_task(relay()), asyncio.create_task(process.wait())
        watch = asyncio.create_task(hang_up())
        reason = "exit"
        try:
            done, _ = await asyncio.wait({ended, watch}, timeout=request["timeout"], return_when=asyncio.FIRST_COMPLETED)
            if watch in done and ended not in done: return
            if ended not in done: reason = "timeout"
            await self.kill(process)
            try: await asyncio.wait_for(out_task, 15)
            except TimeoutError: pass
            seconds = round(time.monotonic() - started, 1)
            changes = {"files": [], "total": 0}
            look = await self.spawn(folder, "changes", stdin=asyncio.subprocess.DEVNULL, stdout=pipe, stderr=asyncio.subprocess.DEVNULL)
            try: changes = json.loads((await asyncio.wait_for(look.communicate(), 15))[0])
            except (TimeoutError, ValueError): await self.kill(look)
            await say(type="end", reason=reason, code=process.returncode, seconds=seconds, dropped=dropped, changes=changes)
        finally:
            for task in (feed_task, out_task, ended, watch): task.cancel()
            await asyncio.gather(feed_task, out_task, ended, watch, return_exceptions=True)
            await self.kill(process)
            self.clean()

    async def serve(self, reader, writer):
        async def say(**event):
            writer.write(json.dumps(event).encode() + b"\n"); await writer.drain()
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 10))
            if request.get("ping"): return await say(type="ready", busy=self.turn.locked())
            argv, numbers = request["argv"], (request["size"], request["timeout"], request["output"])
            if not (isinstance(argv, list) and argv and all(isinstance(a, str) and "\0" not in a for a in argv) and all(type(n) is int and 0 < n <= most for n, most in zip(numbers, (MAX_SIZE, MAX_TIMEOUT, MAX_OUTPUT)))): raise ValueError
            if self.turn.locked(): await say(type="queued")
            # Nothing may arrive before "start", so reading here only notices that the app has gone.
            gone, mine = asyncio.create_task(reader.read(1)), asyncio.create_task(self.turn.acquire())
            await asyncio.wait({gone, mine}, return_when=asyncio.FIRST_COMPLETED)
            if gone.done():
                if not mine.cancel(): self.turn.release()
                return
            gone.cancel(); await asyncio.gather(gone, return_exceptions=True)
            try: await self.run(request, reader, say)
            finally: self.turn.release()
        except (ValueError, KeyError, TypeError, AttributeError, TimeoutError, ConnectionError): pass
        finally:
            writer.close()

async def main(unprivileged=False):
    if not unprivileged and os.geteuid(): raise SystemExit("The command runner must start as root inside its own container, so that it can give each command a separate account.")
    Path(SOCKET).unlink(missing_ok=True)
    WORK.mkdir(exist_ok=True)
    server = await asyncio.start_unix_server(Runner(unprivileged).serve, SOCKET, limit=1_000_000)
    os.chmod(SOCKET, 0o666)  # The folder is what limits access: only the app's account can enter it.
    print("command runner ready", flush=True)
    async with server: await server.serve_forever()

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "--unprivileged-for-tests": child(sys.argv[1], sys.argv[2:])
    else: asyncio.run(main(len(sys.argv) > 1))

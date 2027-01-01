"""The command runner as a plain process, without the container that isolates it. For tests only."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).parents[1]

class Runner:
    def __init__(self):
        self.folder = Path(tempfile.mkdtemp(prefix="mbr-", dir="/tmp"))  # Socket paths must be short.
        self.socket, self.work = str(self.folder / "s"), self.folder / "work"; self.start()
    def start(self):
        env = {**os.environ, "MALLARDBOT_RUNNER_SOCKET": self.socket, "MALLARDBOT_RUNNER_WORK": str(self.work), "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}", "SECRET_IN_RUNNER": "x"}
        self.proc = subprocess.Popen([sys.executable, "-I", str(ROOT / "app/sandbox.py"), "--unprivileged-for-tests"], env=env, stdout=subprocess.PIPE, text=True)
        assert "ready" in self.proc.stdout.readline()
    def kill(self): self.proc.kill(); self.proc.wait()
    def close(self): self.kill(); shutil.rmtree(self.folder, ignore_errors=True)

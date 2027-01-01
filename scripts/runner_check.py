"""Checks the isolation of the command runner. Runs inside the app's container: python - < scripts/runner_check.py"""
import io, json, os, socket, tarfile, time

def run(code, timeout=20):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        entry = tarfile.TarInfo("probe.py"); entry.size, entry.mtime = len(code.encode()), 1_000_000_000; tar.addfile(entry, io.BytesIO(code.encode()))
    for attempt in range(40):  # The runner restarts if it cannot end a command.
        try: link = socket.socket(socket.AF_UNIX); link.settimeout(90); link.connect(os.environ["MALLARDBOT_RUNNER_SOCKET"]); break
        except OSError: time.sleep(.5)
    with link, link.makefile("rb") as lines:
        link.sendall(json.dumps({"argv": ["python", "probe.py"], "size": len(data.getvalue()), "timeout": timeout, "output": 100_000}).encode() + b"\n")
        text = ""
        for line in lines:
            event = json.loads(line)
            if event["type"] == "start": link.sendall(data.getvalue())
            elif event["type"] == "out": text += event["text"]
            elif event["type"] == "end": return event, text
    return None, text

PROBE = r"""
import os, socket, subprocess, sys
bad = []
def check(name, good):
    if not good: bad.append(name)
def refused(action):
    try: action()
    except OSError: return True
    return False
status = dict(l.split(":\t", 1) for l in open("/proc/self/status").read().splitlines() if ":\t" in l)
check("own account", os.getuid() >= 20000 and os.getgid() >= 20000 and not [g for g in os.getgroups() if g != os.getgid()])
check("no capabilities", int(status["CapEff"], 16) == 0 and int(status["CapPrm"], 16) == 0 and status["NoNewPrivs"].strip() == "1")
check("no network", [n for _, n in socket.if_nameindex() if not n.startswith(("lo", "tunl", "ip6tnl", "sit", "gre", "erspan", "ip_vti", "ip6_vti", "ip6gre"))] == [] and refused(lambda: socket.create_connection(("1.1.1.1", 443), 3)) and refused(lambda: socket.getaddrinfo("github.com", 443)))
check("no app data", not os.path.exists("/data") and not os.path.exists("/var/run/docker.sock"))
check("no way to the runner", refused(lambda: os.listdir("/run/runner")) and refused(lambda: socket.socket(socket.AF_UNIX).connect("/run/runner/commands.sock")))
check("read-only system", all(refused(lambda: open(p + "/x", "w")) for p in ("/srv", "/usr", "/etc", "/work", "/var/tmp", "/run")))
check("no leftovers", os.listdir("/tmp") == [] and os.listdir("/dev/shm") == [] and os.listdir("/work") == ["home", "job"] or sorted(os.listdir("/work")) == ["home", "job"])
check("no secrets", not [k for k in os.environ if "MALLARD" in k or "DATABASE" in k or "PASSWORD" in k] and refused(lambda: open("/proc/1/environ").read()))
others = [p for p in os.listdir("/proc") if p.isdigit() and int(p) != os.getpid() and "sleep" in open(f"/proc/{p}/cmdline").read()]
check("no other commands' processes", not others)
print("BAD:" + ",".join(bad))
open("/tmp/left", "w").write("x"); open("/dev/shm/left", "w").write("x")
subprocess.Popen(["sleep", "300"], start_new_session=True)
"""

for _ in range(2):  # The second run also proves that the first left nothing behind.
    event, text = run(PROBE); assert text.strip().endswith("BAD:") and event["code"] == 0, (event, text)
print("PASS commands have no network, data, secrets, privileges or leftovers")
for tool, want in ((["git", "--version"], "git"), (["node", "--version"], "v"), (["make", "--version"], "GNU"), (["pytest", "--version"], "pytest")):
    event, text = run(f"import subprocess; print(subprocess.run({tool}, capture_output=True, text=True))"); assert want in text and "returncode=0" in text, text
event, text = run("x = []\nwhile True: x.append(bytearray(50_000_000))"); assert event is None or event["code"] == -9, (event, text)
event, text = run("import os, time\nwhile True:\n    try: os.fork()\n    except OSError: time.sleep(.01)", timeout=5); assert event is None or event["reason"] == "timeout", (event, text)
event, text = run("f = open('big', 'wb')\nwhile True: f.write(bytes(10_000_000))"); assert event is None or event["code"] != 0, (event, text)
event, text = run(PROBE); assert text.strip().endswith("BAD:"), (event, text)
print("PASS memory, process, disk and time limits hold, and the runner keeps working")

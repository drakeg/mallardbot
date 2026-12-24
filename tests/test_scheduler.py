"""Timing rules, and queue behaviour against a live server that is killed and restarted."""
import time
from datetime import datetime, timedelta, timezone
import pytest, sqlalchemy as sa
from app.db import Schedule
from app.scheduler import next_due
from fake_model import serve
from live import Server, User

def daily(at, zone, days="0123456"): return Schedule(every_minutes=None, at_time=at, days=days, timezone=zone)
def utc(text): return datetime.fromisoformat(text)

@pytest.mark.parametrize("schedule,after,expected", [
    (daily("08:00", "America/New_York"), "2026-12-24T12:59", "2026-12-24T13:00"),
    (daily("08:00", "America/New_York"), "2026-12-24T13:00", "2026-12-25T13:00"),
    (daily("08:00", "America/New_York", "0"), "2026-12-24T13:00", "2026-12-28T13:00"),
    (daily("08:00", "America/New_York", "3"), "2026-12-24T13:00", "2026-12-31T13:00"),
    (daily("08:00", "America/New_York"), "2027-03-13T13:00", "2027-03-14T12:00"),  # Clocks go forward: still 08:00 local.
    (daily("02:30", "America/New_York"), "2027-03-14T00:00", "2027-03-14T07:30"),  # 02:30 does not exist: runs 03:30.
    (daily("01:30", "America/New_York"), "2026-11-01T05:30", "2026-11-02T06:30"),  # 01:30 happens twice: runs once.
    (daily("09:00", "Pacific/Auckland", "0"), "2026-12-24T00:00", "2026-12-27T20:00"),
])
def test_next_local_time(schedule, after, expected): assert next_due(schedule, utc(after)) == utc(expected)

def test_interval_keeps_its_phase_after_downtime():
    s = Schedule(every_minutes=60, next_due_at=utc("2026-12-24T10:10"))
    assert next_due(s, utc("2026-12-24T10:10")) == utc("2026-12-24T11:10")
    assert next_due(s, utc("2026-12-24T15:30")) == utc("2026-12-24T16:10")

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    server, model = Server(tmp_path_factory.mktemp("sched"), MALLARDBOT_SCHEDULER_POLL="0.1"), serve()
    owner = User(server, "/api/bootstrap", {"username": "owner", "password": "safe-password-1234"})
    provider = owner.call("POST", "/api/providers", 201, json={"name": "Fake", "base_url": model.url})["id"]
    base = {"name": "Agent", "instructions": "Help", "provider_id": provider, "model": "m", "tools": ["list_files", "write_file"]}
    class E: pass
    e = E(); e.server, e.model, e.owner, e.base = server, model, owner, base
    e.agent = owner.call("POST", "/api/agents", 201, json=base)["id"]
    e.db = sa.create_engine(server.database)
    yield e
    server.kill()

def make(env, prompt, **extra):
    body = {"name": "Job", "agent_id": env.agent, "prompt": prompt, "every_minutes": 60, **extra}
    return env.owner.call("POST", "/api/schedules", 201, json=body)

def get(env, sid): return next(s for s in env.owner.call("GET", "/api/schedules") if s["id"] == sid)

def wait(env, sid, status, count=1):
    for _ in range(150):
        jobs = get(env, sid)["jobs"]
        if sum(j["status"] == status for j in jobs) >= count: return jobs
        time.sleep(.1)
    raise AssertionError(f"wanted {count} {status}: {jobs}")

def sql(env, statement, **values):
    with env.db.begin() as c: return c.execute(sa.text(statement), values)

def make_due(env, sid, ago=timedelta(0)):
    sql(env, "UPDATE schedules SET next_due_at=:t WHERE id=:i", t=(datetime.now(timezone.utc).replace(tzinfo=None) - ago).isoformat(" "), i=sid)

def retry_now(env, sid): sql(env, "UPDATE schedule_jobs SET next_attempt_at='2020-01-01 00:00:00' WHERE schedule_id=:i AND status='queued'", i=sid)

def test_due_schedule_runs_once_in_its_own_conversation(env):
    s = make(env, "Good morning")
    assert get(env, s["id"])["jobs"] == []
    make_due(env, s["id"], timedelta(hours=5))  # Five missed times become one run.
    job = wait(env, s["id"], "completed")[0]
    time.sleep(.5)
    after = get(env, s["id"])
    assert len(after["jobs"]) == 1 and after["next_due_at"] > job["due_at"]
    messages = env.owner.read(job["chat_id"])["messages"]
    assert [m["content"] for m in messages] == ["Good morning", "Confirmed local model response"]
    assert job["chat_id"] not in [c["id"] for c in env.owner.call("GET", "/api/chats")]
    assert "schedule.run" in {a["action"] for a in env.owner.call("GET", "/api/audit")}

def test_paused_schedule_never_runs_and_resume_starts_from_now(env):
    s = make(env, "Hi", enabled=False)
    make_due(env, s["id"], timedelta(hours=1))
    time.sleep(.5)
    assert get(env, s["id"])["jobs"] == [] and get(env, s["id"])["next_due_at"] is None
    resumed = env.owner.call("PUT", f"/api/schedules/{s['id']}", json={**s, "enabled": True})
    assert datetime.fromisoformat(resumed["next_due_at"]).timestamp() > time.time() + 3000

def test_failure_retries_then_gives_up_and_pause_cancels_a_retry(env):
    s = make(env, "FAIL")
    def queued_after(attempt):
        for _ in range(150):
            job = get(env, s["id"])["jobs"][0]
            if (job["status"], job["attempts"]) == ("queued", attempt): return job
            time.sleep(.1)
        raise AssertionError(job)
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    for attempt in (1, 2):
        job = queued_after(attempt)
        assert "HTTP 500" in job["error"] and job["next_attempt_at"]
        retry_now(env, s["id"])
    job = wait(env, s["id"], "error")[0]
    assert job["attempts"] == 3
    assert [m["role"] for m in env.owner.read(job["chat_id"])["messages"]] == ["user"]  # The prompt is not repeated.
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    queued_after(1)
    env.owner.call("PUT", f"/api/schedules/{s['id']}", json={**s, "enabled": False})
    assert get(env, s["id"])["jobs"][0]["status"] == "cancelled"

def test_disabled_agent_fails_without_retry_and_cannot_be_deleted(env):
    agent = env.owner.call("POST", "/api/agents", 201, json=env.base)["id"]
    s = make(env, "Hi", agent_id=agent)
    env.owner.call("DELETE", f"/api/agents/{agent}", 409)
    env.owner.call("PUT", f"/api/agents/{agent}", json={**env.base, "enabled": False})
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    assert "disabled" in wait(env, s["id"], "error")[0]["error"]
    make(env, "Hi"); env.owner.call("POST", "/api/schedules", 422, json={"name": "Job", "agent_id": agent, "prompt": "x", "every_minutes": 60})

def test_approval_is_still_required_and_blocks_overlap(env):
    s = make(env, 'TOOL write_file {"path":"report.txt","content":"scheduled"}')
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    job = wait(env, s["id"], "waiting")[0]
    assert env.owner.call("GET", "/api/files") == []
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 409)
    make_due(env, s["id"])
    assert "not finished" in wait(env, s["id"], "skipped")[0]["error"]
    call = env.owner.calls(job["chat_id"])[0]["id"]
    env.owner.call("POST", f"/api/tool-calls/{call}/decision", json={"approve": True})
    env.owner.run(f"/api/chats/{job['chat_id']}/resume")
    wait(env, s["id"], "completed")
    assert env.owner.http.get("/api/files/content", params={"path": "report.txt"}).text == "scheduled"

def test_restart_resumes_schedules_and_interrupted_runs(env):
    slow, later = make(env, "SLOW"), make(env, "While you were out")
    env.owner.call("POST", f"/api/schedules/{slow['id']}/run", 202)
    wait(env, slow["id"], "running"); time.sleep(.3)
    env.server.kill()
    make_due(env, later["id"], timedelta(hours=3))
    env.server.start()
    assert len(wait(env, later["id"], "completed")) == 1
    job = wait(env, slow["id"], "queued")[0]
    assert job["attempts"] == 1 and "restarted" in job["error"]
    sql(env, "UPDATE messages SET content='Quick now' WHERE chat_id=:c AND role='user'", c=job["chat_id"])
    retry_now(env, slow["id"])
    done = wait(env, slow["id"], "completed")
    assert len(done) == 1 and done[0]["attempts"] == 2 and done[0]["chat_id"] == job["chat_id"]

def test_delete_stops_work_and_keeps_only_continued_conversations(env):
    s = make(env, "Hello")
    chats = []
    for n in (1, 2):
        env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
        chats.append(wait(env, s["id"], "completed", n)[0]["chat_id"])
    env.owner.send(chats[0], "Tell me more")
    env.owner.call("PUT", f"/api/schedules/{s['id']}", json={**s, "prompt": "SLOW"})
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    running = wait(env, s["id"], "running")[0]["chat_id"]
    env.owner.call("DELETE", f"/api/schedules/{s['id']}")
    env.owner.call("GET", f"/api/chats/{chats[1]}", 404); env.owner.call("GET", f"/api/chats/{running}", 404)
    assert chats[0] in [c["id"] for c in env.owner.call("GET", "/api/chats")]

def test_deleting_a_waiting_conversation_ends_the_job(env):
    s = make(env, 'TOOL write_file {"path":"x.txt","content":"x"}')
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    env.owner.call("DELETE", f"/api/chats/{wait(env, s['id'], 'waiting')[0]['chat_id']}")
    assert wait(env, s["id"], "cancelled")[0]["chat_id"] is None

def test_history_is_pruned(env):
    s = make(env, "Hello")
    for i in range(55): sql(env, "INSERT INTO schedule_jobs (schedule_id, due_at, status, attempts, next_attempt_at, error) VALUES (:s, :d, 'completed', 1, :d, '')", s=s["id"], d=f"2025-01-01 00:{i:02}:00")
    env.owner.call("POST", f"/api/schedules/{s['id']}/run", 202)
    for _ in range(100):
        if sql(env, "SELECT COUNT(*) FROM schedule_jobs WHERE schedule_id=:s", s=s["id"]).scalar() == 50: return
        time.sleep(.1)
    raise AssertionError("not pruned")

def test_validation_isolation_and_disabled_accounts(env):
    good = {"name": "Job", "agent_id": env.agent, "prompt": "x"}
    for bad in ({}, {"every_minutes": 5}, {"every_minutes": 60, "at_time": "08:00", "days": [1]}, {"at_time": "08:00"}, {"at_time": "24:00", "days": [1]},
            {"at_time": "08:00", "days": [7]}, *({"at_time": "08:00", "days": [1], "timezone": z} for z in ("Mars/Base", "../../etc/passwd", "America", ""))):
        env.owner.call("POST", "/api/schedules", 422, json={**good, **bad})
    mate = env.owner.call("POST", "/api/users", 201, json={"username": "mate", "password": "member-password-1"})["id"]
    user = User(env.server, "/api/login", {"username": "mate", "password": "member-password-1"})
    theirs = user.call("POST", "/api/schedules", 201, json={**good, "every_minutes": 60})["id"]
    mine = make(env, "Hi")["id"]
    for method, path in (("PUT", ""), ("DELETE", ""), ("POST", "/run")): user.call(method, f"/api/schedules/{mine}{path}", 404, json={**good, "every_minutes": 60})
    assert [s["id"] for s in user.call("GET", "/api/schedules")] == [theirs]
    env.owner.call("PUT", f"/api/users/{mate}", json={"role": "member", "enabled": False})
    make_due(env, theirs)
    time.sleep(.5)
    assert sql(env, "SELECT COUNT(*) FROM schedule_jobs WHERE schedule_id=:s", s=theirs).scalar() == 0

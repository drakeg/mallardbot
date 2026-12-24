"""Scheduled agent runs: a persistent queue driven by one polling task.

A due schedule and its queue entry are written in one transaction, and (schedule, due time) is
unique, so a restart or a second tick cannot queue the same run twice. Runs use the ordinary
engine: grants, approvals and the audit log apply exactly as they do in a chat.
"""
import asyncio
import os
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from . import notify, runner
from .db import SessionLocal, Audit, Chat, Message, Run, Schedule, ScheduleJob, User, now

POLL_SECONDS = float(os.getenv("MALLARDBOT_SCHEDULER_POLL", "5"))
MAX_CONCURRENT = 2
MAX_ATTEMPTS = 3
RETRY_MINUTES = (1, 5)
KEEP_RUNS = 50
KEEP_SKIPPED = 20
OPEN = ("queued", "running", "waiting")

def next_due(schedule, after):
    """First due time after `after` (naive UTC). A time skipped by a clock change runs an hour later; a repeated one runs once."""
    if schedule.every_minutes:
        step, base = timedelta(minutes=schedule.every_minutes), schedule.next_due_at or after
        return base if base > after else base + ((after - base) // step + 1) * step
    zone = ZoneInfo(schedule.timezone)
    today = after.replace(tzinfo=timezone.utc).astimezone(zone).date()
    for offset in range(9):
        day = today + timedelta(days=offset)
        if str(day.weekday()) in schedule.days:
            due = datetime.combine(day, time.fromisoformat(schedule.at_time), zone).astimezone(timezone.utc).replace(tzinfo=None)
            if due > after:
                return due
    raise ValueError("Schedule has no days")

def open_job(db, schedule_id):
    return db.scalar(select(ScheduleJob).where(ScheduleJob.schedule_id == schedule_id, ScheduleJob.status.in_(OPEN)))

def newest_run(db, chat_id):
    return db.scalar(select(Run).where(Run.chat_id == chat_id).order_by(Run.id.desc()).limit(1))

def finish(db, job, status, error=""):
    job.status, job.error, job.finished_at = status, error, now()
    db.flush()
    if status == "error": tell(db, job, "failed")
    prune(db, job.schedule_id)

def tell(db, job, what):
    schedule = db.get(Schedule, job.schedule_id)
    notify.add(db, schedule.user_id, f"schedule.{what}", f"{schedule.name}: " + {"failed": "the run failed", "waiting": "needs your approval"}[what], job.chat_id)

def remove_conversation(db, chat_id):
    """Delete a scheduled conversation, unless the user carried it on. Then it moves to their normal list."""
    newest = newest_run(db, chat_id) if chat_id else None
    if newest and newest.status in ("running", "awaiting_approval"):
        return
    if chat_id and db.scalar(select(func.count(Message.id)).where(Message.chat_id == chat_id, Message.role == "user")) <= 1:
        runner.delete_chat_rows(db, chat_id)

def prune(db, schedule_id):
    for skipped, keep in ((False, KEEP_RUNS), (True, KEEP_SKIPPED)):
        kind = ScheduleJob.status == "skipped" if skipped else ScheduleJob.status.in_(("completed", "error", "cancelled"))
        for job in db.scalars(select(ScheduleJob).where(ScheduleJob.schedule_id == schedule_id, kind).order_by(ScheduleJob.id.desc()).offset(keep)).all():
            chat_id = job.chat_id
            db.delete(job)
            db.flush()
            remove_conversation(db, chat_id)

def enqueue(db, at):
    due = db.scalars(select(Schedule).join(User, User.id == Schedule.user_id)
        .where(Schedule.enabled == True, User.enabled == True, Schedule.next_due_at <= at).order_by(Schedule.next_due_at)).all()
    for s in due:
        when = s.next_due_at
        # Several missed times, such as after downtime, become one catch-up run.
        if db.execute(update(Schedule).where(Schedule.id == s.id, Schedule.enabled == True, Schedule.next_due_at == when)
                .values(next_due_at=next_due(s, at)).execution_options(synchronize_session=False)).rowcount \
                and not db.scalar(select(ScheduleJob.id).where(ScheduleJob.schedule_id == s.id, ScheduleJob.due_at == when)):
            busy = open_job(db, s.id)
            job = ScheduleJob(schedule_id=s.id, due_at=when, status="skipped" if busy else "queued")
            db.add(job)
            if busy:
                finish(db, job, "skipped", "The previous run had not finished.")
        db.commit()

def reconcile(db, at):
    """Copy run results into the queue. Reads only stored state, so it also recovers from a crash."""
    for job in db.scalars(select(ScheduleJob).where(ScheduleJob.status.in_(("running", "waiting")))).all():
        run = newest_run(db, job.chat_id) if job.chat_id else None
        if not run:
            finish(db, job, "cancelled", "The conversation was deleted.")
        else:
            job.run_id = run.id  # The user may have retried by hand.
            if run.status in ("running", "awaiting_approval"):
                status = "running" if run.status == "running" else "waiting"
                if status == "waiting" and job.status != "waiting": tell(db, job, "waiting")
                job.status = status
            elif run.status in ("completed", "cancelled"):
                finish(db, job, run.status)
            elif run.retryable and job.attempts < MAX_ATTEMPTS:
                job.status, job.error = "queued", run.error
                job.next_attempt_at = at + timedelta(minutes=RETRY_MINUTES[job.attempts - 1])
            else:
                finish(db, job, "error", run.error or "The run was interrupted.")
        db.commit()

def begin(db, job):
    """Start one queued job. The claim, conversation and run are committed together. Returns the run to start, if any."""
    schedule = db.get(Schedule, job.schedule_id)
    user = db.get(User, schedule.user_id)
    if not user.enabled:
        return finish(db, job, "cancelled", "The account is disabled.")
    chat, content = db.get(Chat, job.chat_id) if job.chat_id else None, None
    if chat:
        newest = newest_run(db, chat.id)
        if newest and newest.id != job.run_id:
            job.status = "running"  # Retried by hand; reconcile follows that run.
            return
    elif job.attempts:
        return finish(db, job, "cancelled", "The conversation was deleted.")
    else:
        chat, content = Chat(user_id=user.id, agent_id=schedule.agent_id, title=f"{schedule.name} (scheduled)"), schedule.prompt
        db.add(chat)
        db.flush()
    run = runner.open_run(db, chat, user, content)
    job.status, job.attempts, job.chat_id, job.run_id = "running", job.attempts + 1, chat.id, run.id
    db.add(Audit(actor_id=user.id, action="schedule.run", details=f"schedule={schedule.id} job={job.id} attempt={job.attempts} chat={chat.id}"))
    return run.id, chat.id, user.id

def dispatch(db, at):
    free = MAX_CONCURRENT - db.scalar(select(func.count(ScheduleJob.id)).where(ScheduleJob.status == "running"))
    for job_id in db.scalars(select(ScheduleJob.id).where(ScheduleJob.status == "queued", ScheduleJob.next_attempt_at <= at).order_by(ScheduleJob.next_attempt_at, ScheduleJob.id)).all():
        if free <= 0:
            return
        job = db.get(ScheduleJob, job_id)
        try:
            started = begin(db, job)
            db.commit()
        except runner.Rejected as exc:
            db.rollback()
            if exc.status != 429:  # A busy user keeps their place in the queue.
                finish(db, db.get(ScheduleJob, job_id), "error", str(exc))
                db.commit()
            continue
        if started:
            runner.start(*started)
            free -= 1

def tick():
    with SessionLocal() as db:
        at = now()
        for step in (reconcile, enqueue, dispatch):
            try:
                step(db, at)
            except IntegrityError:
                db.rollback()  # Lost a race with a manual run; the next tick sees the new state.

async def loop():
    while True:
        try:
            tick()
        except Exception as exc:
            print(f"scheduler tick failed: {type(exc).__name__}", flush=True)
        await asyncio.sleep(POLL_SECONDS)

async def deliver_loop():
    """Separate from the queue, so a slow mail server cannot delay schedules."""
    while True:
        try:
            await notify.deliver()
        except Exception as exc:
            print(f"notification delivery failed: {type(exc).__name__}", flush=True)
        await asyncio.sleep(POLL_SECONDS)

def cancel_queued(db, schedule_id, reason):
    for job in db.scalars(select(ScheduleJob).where(ScheduleJob.schedule_id == schedule_id, ScheduleJob.status == "queued")).all():
        finish(db, job, "cancelled", reason)

async def remove(db, schedule):
    """Stop active work, then delete the schedule with its history."""
    schedule.enabled = False
    cancel_queued(db, schedule.id, "The schedule was deleted.")
    active = open_job(db, schedule.id)
    run_id = active.run_id if active else None
    db.commit()
    if run_id:
        await runner.cancel(run_id)
    chats = db.scalars(select(ScheduleJob.chat_id).where(ScheduleJob.schedule_id == schedule.id, ScheduleJob.chat_id.is_not(None))).all()
    db.execute(delete(ScheduleJob).where(ScheduleJob.schedule_id == schedule.id))
    for chat_id in chats:
        remove_conversation(db, chat_id)
    db.delete(schedule)
    db.commit()

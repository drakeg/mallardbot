"""In-app notifications, optionally copied to one connector per user.

Outgoing copies wait in the database, so a restart does not lose them. A crash between sending
and recording can send one twice.
"""
import os
from datetime import timedelta
from sqlalchemy import delete, select, update
from . import connectors
from .db import SessionLocal, Connector, Notification, NotifyPref, now
from .tools import ToolError

KEEP = 100
MAX_ATTEMPTS = 3
RETRY_MINUTES = (1, 5, 5)

def add(db, user_id, kind, title, chat_id=None):
    connector_id = db.scalar(select(NotifyPref.connector_id).join(Connector, Connector.id == NotifyPref.connector_id)
        .where(NotifyPref.user_id == user_id, Connector.enabled == True))
    db.add(Notification(user_id=user_id, kind=kind, title=title[:200], chat_id=chat_id, connector_id=connector_id, delivery="pending" if connector_id else ""))
    db.flush()
    old = db.scalars(select(Notification.id).where(Notification.user_id == user_id).order_by(Notification.id.desc()).offset(KEEP)).all()
    if old: db.execute(delete(Notification).where(Notification.id.in_(old)))

def link(chat_id):
    base = os.getenv("MALLARDBOT_PUBLIC_URL", "").strip().rstrip("/")
    return f"{base}/#chat-{chat_id}" if base and chat_id else base

async def deliver():
    with SessionLocal() as db:
        due = db.scalars(select(Notification.id).where(Notification.delivery == "pending", Notification.next_attempt_at <= now()).order_by(Notification.id).limit(20)).all()
    for item_id in due:
        with SessionLocal() as db:
            item = db.get(Notification, item_id)
            if not item: continue
            connector = db.get(Connector, item.connector_id) if item.connector_id else None
            item.attempts += 1
            item.next_attempt_at = now() + timedelta(minutes=RETRY_MINUTES[min(item.attempts, MAX_ATTEMPTS) - 1])
            attempts, title, address = item.attempts, item.title, link(item.chat_id)
            db.commit()
        status, error = "sent", ""
        try:
            if not connector or not connector.enabled:
                attempts = MAX_ATTEMPTS
                raise ToolError("The connector was removed or turned off")
            await connectors.send(connector, title, "", address)
        except ToolError as exc:
            status, error = "failed" if attempts >= MAX_ATTEMPTS else "pending", str(exc)
        except Exception as exc:
            print(f"notification failed: {type(exc).__name__}", flush=True)
            status, error = "failed", "Sending failed unexpectedly"
        with SessionLocal() as db:
            db.execute(update(Notification).where(Notification.id == item_id).values(delivery=status, delivery_error=error))
            db.commit()

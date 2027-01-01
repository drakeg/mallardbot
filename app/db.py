"""Persistent database schema and application-owned configuration."""
import os
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, create_engine, event, false, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

DATA_DIR = Path(os.getenv("MALLARDBOT_DATA_DIR", "./data")).expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_URL = make_url(os.getenv("DATABASE_URL") or f"sqlite:///{DATA_DIR / 'mallardbot.sqlite3'}")
if DATABASE_URL.drivername in ("postgres", "postgresql"):
    DATABASE_URL = DATABASE_URL.set(drivername="postgresql+psycopg")
IS_SQLITE = DATABASE_URL.get_backend_name() == "sqlite"
SQLITE_ARGS = {"check_same_thread": False, "timeout": 15} if IS_SQLITE else {}
engine = create_engine(DATABASE_URL, connect_args=SQLITE_ARGS, pool_pre_ping=True)
if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def configure_sqlite(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=15000")
        cur.close()
else:
    def _clean(row):
        clean = lambda v: v.replace("\x00", "") if isinstance(v, str) else v
        return {k: clean(v) for k, v in row.items()} if isinstance(row, Mapping) else tuple(map(clean, row))
    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def strip_nul(conn, cursor, statement, parameters, context, executemany):
        # PostgreSQL text cannot hold NUL, which model output and pasted text may contain.
        # SQLAlchemy insertmanyvalues may report executemany=True even though
        # it has flattened rows into one named parameter mapping.
        if isinstance(parameters, Mapping):
            return statement, _clean(parameters)
        if executemany and parameters and isinstance(parameters[0], (Mapping, tuple, list)):
            return statement, [_clean(row) for row in parameters]
        return statement, _clean(parameters or {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text())
    role: Mapped[str] = mapped_column(String(20), default="member")
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class LoginSession(Base):
    __tablename__ = "login_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csrf_token: Mapped[str] = mapped_column(String(80))
    expires_at: Mapped[datetime] = mapped_column(DateTime())
    revoked: Mapped[bool] = mapped_column(Boolean(), default=False)

class Provider(Base):
    __tablename__ = "providers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    base_url: Mapped[str] = mapped_column(String(500))
    encrypted_key: Mapped[str] = mapped_column(Text(), default="")
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)

class Agent(Base):
    __tablename__ = "agents"
    avatar: Mapped[str] = mapped_column(String(20), default="mallard", server_default="mallard")
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text(), default="")
    instructions: Mapped[str] = mapped_column(Text(), default="Be helpful, precise, and transparent.")
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id"))
    model: Mapped[str] = mapped_column(String(200))
    temperature: Mapped[float] = mapped_column(Float(), default=0.7)
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)

class AgentMemory(Base):
    __tablename__ = "agent_memories"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    content: Mapped[str] = mapped_column(Text())

class Chat(Base):
    __tablename__ = "chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"))
    workspace_auto_tools: Mapped[str] = mapped_column(String(100), default="", server_default="")
    title: Mapped[str] = mapped_column(String(160), default="New conversation")
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text())
    agent_name: Mapped[str] = mapped_column(String(80), default="", server_default="")  # Kept as text so history survives renames.
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text())

class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(Integer(), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[str] = mapped_column(Text(), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class AgentTool(Base):
    """Explicit tool grant. An agent without a row here cannot use the tool."""
    __tablename__ = "agent_tools"
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    tool: Mapped[str] = mapped_column(String(60), primary_key=True)

ACTIVE_RUN = text("status IN ('running', 'awaiting_approval')")

class Run(Base):
    """One agent turn. Status: running, awaiting_approval, completed, cancelled, error, interrupted."""
    __tablename__ = "runs"
    __table_args__ = (Index("uq_runs_one_active_per_chat", "chat_id", unique=True, sqlite_where=ACTIVE_RUN, postgresql_where=ACTIVE_RUN),)
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="running")
    steps: Mapped[int] = mapped_column(Integer(), default=0)
    error: Mapped[str] = mapped_column(Text(), default="")
    retryable: Mapped[bool] = mapped_column(Boolean(), default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class ToolCall(Base):
    """Status: pending, approved, executing, done, error, denied, cancelled."""
    __tablename__ = "tool_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    tool: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[str] = mapped_column(Text(), default="{}")
    label: Mapped[str] = mapped_column(String(250), default="", server_default="")  # MCP calls: server and tool name at the time.
    binding: Mapped[str] = mapped_column(String(64), default="", server_default="")
    scope_approved: Mapped[bool] = mapped_column(Boolean(), default=False, server_default=false())
    preview: Mapped[str] = mapped_column(Text(), default="", server_default="")  # What the user was shown, for calls that binding ties to it.
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[str] = mapped_column(Text(), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class Schedule(Base):
    """A saved prompt with either an interval (every_minutes) or a local time on chosen weekdays."""
    __tablename__ = "schedules"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    prompt: Mapped[str] = mapped_column(Text())
    every_minutes: Mapped[int | None] = mapped_column(Integer())
    at_time: Mapped[str] = mapped_column(String(5), default="")
    days: Mapped[str] = mapped_column(String(7), default="")  # Weekday digits, Monday is 0.
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)
    next_due_at: Mapped[datetime] = mapped_column(DateTime(), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

OPEN_JOB = text("status IN ('queued', 'running', 'waiting')")

class ScheduleJob(Base):
    """Queue entry. Status: queued, running, waiting (approval), completed, error, cancelled, skipped."""
    __tablename__ = "schedule_jobs"
    __table_args__ = (UniqueConstraint("schedule_id", "due_at", name="uq_schedule_jobs_due"),
        Index("uq_schedule_jobs_one_open", "schedule_id", unique=True, sqlite_where=OPEN_JOB, postgresql_where=OPEN_JOB),)
    id: Mapped[int] = mapped_column(primary_key=True)
    schedule_id: Mapped[int] = mapped_column(ForeignKey("schedules.id", ondelete="CASCADE"))
    due_at: Mapped[datetime] = mapped_column(DateTime())
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer(), default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(), default=now)
    chat_id: Mapped[int | None] = mapped_column(ForeignKey("chats.id", ondelete="SET NULL"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    error: Mapped[str] = mapped_column(Text(), default="")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime())

class AgentHandoff(Base):
    """Permission for one agent to pass a conversation to another."""
    __tablename__ = "agent_handoffs"
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)

class Connector(Base):
    """config is safe to show to administrators; URLs and passwords are only in encrypted_secret."""
    __tablename__ = "connectors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    config: Mapped[str] = mapped_column(Text(), default="{}")
    encrypted_secret: Mapped[str] = mapped_column(Text(), default="")
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)

class McpServer(Base):
    """identity changes with the address, which ends earlier grants. The URL and token are only in encrypted_secret."""
    __tablename__ = "mcp_servers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    config: Mapped[str] = mapped_column(Text(), default="{}")
    encrypted_secret: Mapped[str] = mapped_column(Text(), default="")
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)
    identity: Mapped[str] = mapped_column(String(32), default="")
    protocol: Mapped[str] = mapped_column(String(16), default="")
    tools: Mapped[str] = mapped_column(Text(), default="[]")
    skipped: Mapped[str] = mapped_column(Text(), default="[]")
    error: Mapped[str] = mapped_column(Text(), default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime())

class AgentMcpTool(Base):
    """Grant of one MCP tool, valid only for the definition the administrator saw."""
    __tablename__ = "agent_mcp_tools"
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True)
    tool: Mapped[str] = mapped_column(String(128), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))

class McpAccount(Base):
    """One person's sign-in to an OAuth MCP server. identity ties it to the address it was made for."""
    __tablename__ = "mcp_accounts"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True)
    identity: Mapped[str] = mapped_column(String(32))
    encrypted_secret: Mapped[str] = mapped_column(Text())
    error: Mapped[str] = mapped_column(Text(), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class GitAccount(Base):
    """One person's GitHub token, used only for the Git tools in their own conversations."""
    __tablename__ = "git_accounts"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    login: Mapped[str] = mapped_column(String(100))
    encrypted_secret: Mapped[str] = mapped_column(Text())
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class RepoRule(Base):
    """One person's choice for one action in one repository. No row means the usual approval. See app/rules.py."""
    __tablename__ = "repo_rules"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    repo: Mapped[str] = mapped_column(String(210), primary_key=True)  # owner/name in lower case
    action: Mapped[str] = mapped_column(String(20), primary_key=True)
    rule: Mapped[str] = mapped_column(String(10))

class WorkItem(Base):
    """A task one person's agents share across conversations, and with the people in WorkShare. Status: open, in_progress, blocked, done."""
    __tablename__ = "work_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agents.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    details: Mapped[str] = mapped_column(Text(), default="")
    status: Mapped[str] = mapped_column(String(16), default="open")
    version: Mapped[int] = mapped_column(Integer(), default=1)  # An edit must name the version it started from.
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class WorkNote(Base):
    """One line of an item's history. agent_name is empty when the person wrote it."""
    __tablename__ = "work_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("work_items.id", ondelete="CASCADE"), index=True)
    chat_id: Mapped[int | None] = mapped_column(ForeignKey("chats.id", ondelete="SET NULL"))
    agent_name: Mapped[str] = mapped_column(String(80), default="")
    author: Mapped[str] = mapped_column(String(80), default="", server_default="")  # Username. Empty on notes from before sharing: the item's owner.
    content: Mapped[str] = mapped_column(Text())
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class WorkShare(Base):
    """Someone else who can see an item. role: view or edit. No row means no access."""
    __tablename__ = "work_shares"
    item_id: Mapped[int] = mapped_column(ForeignKey("work_items.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(10))

class CommandRun(Base):
    """Log of every command that was started. Kept when its conversation is deleted. Status: running, finished, timeout, stopped, failed, interrupted."""
    __tablename__ = "command_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer())
    chat_id: Mapped[int | None] = mapped_column(Integer())
    agent_name: Mapped[str] = mapped_column(String(80), default="")
    command: Mapped[str] = mapped_column(Text())
    path: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(16), default="running")
    exit_code: Mapped[int | None] = mapped_column(Integer())
    seconds: Mapped[float | None] = mapped_column(Float())
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class Trigger(Base):
    """A webhook address that starts an agent. encrypted_secret holds the address token and signing secret."""
    __tablename__ = "triggers"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    prompt: Mapped[str] = mapped_column(Text())
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    encrypted_secret: Mapped[str] = mapped_column(Text())
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)

class Bot(Base):
    """A Telegram or Discord bot. status: empty (starting), connected, error."""
    __tablename__ = "bots"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    encrypted_secret: Mapped[str] = mapped_column(Text())
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True)
    username: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="")
    error: Mapped[str] = mapped_column(Text(), default="")
    cursor: Mapped[str] = mapped_column(String(40), default="")  # Telegram: the next update to ask for.

class BotLink(Base):
    """Connects one Telegram or Discord account to one MallardBot account. address is where replies go."""
    __tablename__ = "bot_links"
    __table_args__ = (UniqueConstraint("bot_id", "external_id", name="uq_bot_links_external"), UniqueConstraint("bot_id", "user_id", name="uq_bot_links_user"))
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(40))
    address: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(100), default="")
    chat_id: Mapped[int | None] = mapped_column(ForeignKey("chats.id", ondelete="SET NULL"))

class InboundEvent(Base):
    """One webhook call or bot message. Status is as in ScheduleJob. reply: empty, pending, sent, failed (bots only)."""
    __tablename__ = "inbound_events"
    __table_args__ = (UniqueConstraint("trigger_id", "key", name="uq_inbound_trigger_key"), UniqueConstraint("link_id", "key", name="uq_inbound_link_key"))
    id: Mapped[int] = mapped_column(primary_key=True)
    trigger_id: Mapped[int | None] = mapped_column(ForeignKey("triggers.id", ondelete="CASCADE"))
    link_id: Mapped[int | None] = mapped_column(ForeignKey("bot_links.id", ondelete="CASCADE"))
    key: Mapped[str | None] = mapped_column(String(200))  # The sender's own id for this delivery, so a repeat is ignored.
    content: Mapped[str] = mapped_column(Text())
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer(), default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(), default=now)
    chat_id: Mapped[int | None] = mapped_column(ForeignKey("chats.id", ondelete="SET NULL"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    error: Mapped[str] = mapped_column(Text(), default="")
    answer: Mapped[str] = mapped_column(Text(), default="")
    reply: Mapped[str] = mapped_column(String(16), default="", index=True)
    reply_attempts: Mapped[int] = mapped_column(Integer(), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime())

class NotifyPref(Base):
    __tablename__ = "notify_prefs"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    connector_id: Mapped[int] = mapped_column(ForeignKey("connectors.id", ondelete="CASCADE"))

class Notification(Base):
    """delivery: empty (in-app only), pending, sent, failed."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(200))
    chat_id: Mapped[int | None] = mapped_column(ForeignKey("chats.id", ondelete="SET NULL"))
    read: Mapped[bool] = mapped_column(Boolean(), default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=now)
    connector_id: Mapped[int | None] = mapped_column(ForeignKey("connectors.id", ondelete="SET NULL"))
    delivery: Mapped[str] = mapped_column(String(16), default="", index=True)
    attempts: Mapped[int] = mapped_column(Integer(), default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(), default=now)
    delivery_error: Mapped[str] = mapped_column(Text(), default="")

# --- Migrations ------------------------------------------------------------

LOCK_BOOTSTRAP, LOCK_MIGRATE = 7236001, 7236002  # Application-chosen PostgreSQL advisory lock ids.

def exclusive(db, lock):
    """Serialize a critical section across threads and processes until the transaction ends."""
    db.execute(text("BEGIN IMMEDIATE") if IS_SQLITE else text(f"SELECT pg_advisory_xact_lock({lock})"))

def maintenance_engine(begin="BEGIN IMMEDIATE", **options):
    """Single-use connections. On SQLite this makes DDL transactional, which the driver default does not."""
    eng = create_engine(DATABASE_URL, connect_args=SQLITE_ARGS, poolclass=NullPool, **options)
    if IS_SQLITE:
        @event.listens_for(eng, "connect")
        def manual(conn, _): conn.isolation_level = None
        @event.listens_for(eng, "begin")
        def start(conn): conn.exec_driver_sql(begin)
    return eng

# Columns that identify a database created by v0.1 or v0.2, which had no migration history.
LEGACY = {"users": {"username", "password_hash", "role"}, "login_sessions": {"token_hash", "csrf_token"}, "providers": {"base_url", "encrypted_key"},
    "agents": {"provider_id", "instructions"}, "chats": {"agent_id", "title"}, "messages": {"chat_id", "content"}, "settings": {"key", "value"}, "audit": {"action", "details"}}

def check_adoptable(conn):
    found = inspect(conn)
    names = set(found.get_table_names())
    if "alembic_version" in names or not names & set(LEGACY):
        return
    for table, columns in LEGACY.items():
        if table not in names or not columns <= {c["name"] for c in found.get_columns(table)}:
            raise RuntimeError(f"This database has tables that are not MallardBot's (problem: '{table}'). Use a separate database.")

def alembic_config(conn=None):
    from alembic.config import Config
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["connection"] = conn
    return config

def upgrade(conn, revision="head"):
    from alembic import command
    check_adoptable(conn)
    command.upgrade(alembic_config(conn), revision)

def enable_wal(seconds=30):
    """The mode is stored in the file. SQLite ignores busy_timeout for this change, so wait for other processes here."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            return
        except OperationalError:
            if time.monotonic() > deadline: raise
            time.sleep(.05)

def migrate():
    """Create, adopt or upgrade the database in one transaction. A failure leaves it unchanged."""
    if IS_SQLITE:
        enable_wal()
    with maintenance_engine().begin() as conn:
        if not IS_SQLITE:
            exclusive(conn, LOCK_MIGRATE)
        upgrade(conn)

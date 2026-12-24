"""Scheduler: schedules, their job queue, and whether a failed run is worth retrying."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

OPEN = sa.text("status IN ('queued', 'running', 'waiting')")

def upgrade():
    op.add_column("runs", sa.Column("retryable", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table("schedules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.Integer(), sa.ForeignKey("agents.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("every_minutes", sa.Integer()),
        sa.Column("at_time", sa.String(5), nullable=False),
        sa.Column("days", sa.String(7), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("next_due_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False))
    for column in ("agent_id", "next_due_at", "user_id"):
        op.create_index(f"ix_schedules_{column}", "schedules", [column])
    op.create_table("schedule_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("schedule_id", sa.Integer(), sa.ForeignKey("schedules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("chat_id", sa.Integer(), sa.ForeignKey("chats.id", ondelete="SET NULL")),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("runs.id", ondelete="SET NULL")),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.DateTime()),
        sa.UniqueConstraint("schedule_id", "due_at", name="uq_schedule_jobs_due"))
    op.create_index("ix_schedule_jobs_chat_id", "schedule_jobs", ["chat_id"])
    op.create_index("ix_schedule_jobs_status", "schedule_jobs", ["status"])
    op.create_index("uq_schedule_jobs_one_open", "schedule_jobs", ["schedule_id"], unique=True, sqlite_where=OPEN, postgresql_where=OPEN)

def downgrade():
    raise NotImplementedError("Restore a backup instead")

"""v0.2 tables: tool grants, runs and tool calls. Skips any that v0.2 already created."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

ACTIVE = sa.text("status IN ('running', 'awaiting_approval')")

def upgrade():
    op.create_table("agent_tools",
        sa.Column("agent_id", sa.Integer(), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tool", sa.String(60), primary_key=True), if_not_exists=True)
    op.create_table("runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("chat_id", sa.Integer(), sa.ForeignKey("chats.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("steps", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False), if_not_exists=True)
    op.create_index("ix_runs_chat_id", "runs", ["chat_id"], if_not_exists=True)
    op.create_index("uq_runs_one_active_per_chat", "runs", ["chat_id"], unique=True, sqlite_where=ACTIVE, postgresql_where=ACTIVE, if_not_exists=True)
    op.create_table("tool_calls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chat_id", sa.Integer(), sa.ForeignKey("chats.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tool", sa.String(60), nullable=False),
        sa.Column("arguments", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False), if_not_exists=True)
    for column in ("chat_id", "message_id", "run_id"):
        op.create_index(f"ix_tool_calls_{column}", "tool_calls", [column], if_not_exists=True)

def downgrade():
    raise NotImplementedError("Restore a backup instead")

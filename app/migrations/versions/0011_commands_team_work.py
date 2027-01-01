"""Command log, work items shared with other people, and who wrote each note."""
from alembic import op
import sqlalchemy as sa
revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("work_notes", sa.Column("author", sa.String(80), nullable=False, server_default=""))
    op.create_table("work_shares",
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("work_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(10), nullable=False))
    op.create_index("ix_work_shares_user_id", "work_shares", ["user_id"])
    op.create_table("command_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("chat_id", sa.Integer()),
        sa.Column("agent_name", sa.String(80), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("path", sa.String(300), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("exit_code", sa.Integer()),
        sa.Column("seconds", sa.Float()),
        sa.Column("created_at", sa.DateTime(), nullable=False))

def downgrade():
    op.drop_table("command_runs")
    op.drop_table("work_shares")
    op.drop_column("work_notes", "author")

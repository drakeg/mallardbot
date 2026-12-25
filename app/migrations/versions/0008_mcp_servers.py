"""MCP servers, per-agent tool grants, and the definition each tool call was approved for."""
from alembic import op
import sqlalchemy as sa
revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("mcp_servers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("config", sa.Text(), nullable=False),
        sa.Column("encrypted_secret", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("identity", sa.String(32), nullable=False),
        sa.Column("protocol", sa.String(16), nullable=False),
        sa.Column("tools", sa.Text(), nullable=False),
        sa.Column("skipped", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime()))
    op.create_table("agent_mcp_tools",
        sa.Column("agent_id", sa.Integer(), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tool", sa.String(128), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False))
    op.add_column("tool_calls", sa.Column("label", sa.String(250), nullable=False, server_default=""))
    op.add_column("tool_calls", sa.Column("binding", sa.String(64), nullable=False, server_default=""))

def downgrade():
    op.drop_column("tool_calls", "binding")
    op.drop_column("tool_calls", "label")
    op.drop_table("agent_mcp_tools")
    op.drop_table("mcp_servers")

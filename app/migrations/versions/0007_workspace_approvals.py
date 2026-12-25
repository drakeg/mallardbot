"""Conversation-scoped workspace approval and provenance."""
from alembic import op
import sqlalchemy as sa
revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("chats", sa.Column("workspace_auto_tools", sa.String(100), nullable=False, server_default=""))
    op.add_column("tool_calls", sa.Column("scope_approved", sa.Boolean(), nullable=False, server_default=sa.false()))

def downgrade():
    op.drop_column("tool_calls", "scope_approved")
    op.drop_column("chats", "workspace_auto_tools")

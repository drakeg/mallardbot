"""Agent avatar selection."""
from alembic import op
import sqlalchemy as sa
revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("agents", sa.Column("avatar", sa.String(20), nullable=False, server_default="mallard"))

def downgrade():
    op.drop_column("agents", "avatar")

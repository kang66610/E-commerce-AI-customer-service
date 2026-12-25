"""Store catalog descriptions on products."""
import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("description", sa.String(length=500), nullable=False, server_default=""))


def downgrade():
    op.drop_column("products", "description")

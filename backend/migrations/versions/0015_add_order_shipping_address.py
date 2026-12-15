"""Add editable shipping address for high-risk address changes."""

from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders", sa.Column("shipping_address", sa.String(200), nullable=True))


def downgrade():
    op.drop_column("orders", "shipping_address")

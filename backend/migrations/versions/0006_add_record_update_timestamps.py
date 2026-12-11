"""Add record update timestamps."""

from alembic import op
import sqlalchemy as sa


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("products", "orders"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True),
                                       server_default=sa.func.now(), nullable=False))


def downgrade():
    for table in ("orders", "products"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("updated_at")

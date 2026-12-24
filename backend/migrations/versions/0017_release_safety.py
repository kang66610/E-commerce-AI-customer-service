"""Track worker health and refund obligations for cancelled purchases."""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("worker_heartbeats",
                    sa.Column("worker_id", sa.String(80), primary_key=True),
                    sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False))
    op.add_column("orders", sa.Column("cancel_refund_status", sa.String(16)))
    op.add_column("orders", sa.Column("cancel_refund_reference", sa.String(100)))
    op.add_column("orders", sa.Column("cancel_refunded_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_cancel_refund_reference", "orders", ["cancel_refund_reference"])
    op.execute("UPDATE orders SET cancel_refund_status='pending' WHERE status='cancelled' AND paid_cents>0")


def downgrade():
    op.drop_table("worker_heartbeats")
    op.drop_column("orders", "cancel_refunded_at")
    op.drop_column("orders", "cancel_refund_reference")
    op.drop_column("orders", "cancel_refund_status")

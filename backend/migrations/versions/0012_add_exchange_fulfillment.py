"""Track exchange shipments separately from refunds and customer returns."""

from alembic import op
import sqlalchemy as sa


revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

RETURN_STATES = ("requested", "approved", "rejected", "return_shipped", "inspected",
                 "refund_approved", "refund_pending", "refund_failed", "refunded")
EXCHANGE_STATES = ("replacement_shipped", "exchanged")


def upgrade():
    with op.batch_alter_table("return_cases") as batch:
        batch.add_column(sa.Column("service_kind", sa.String(12), server_default="return", nullable=False))
        batch.add_column(sa.Column("replacement_tracking_no", sa.String(60)))
        batch.drop_constraint("ck_return_case_status", type_="check")
        batch.create_check_constraint("ck_return_case_status", f"status IN {RETURN_STATES + EXCHANGE_STATES}")
        batch.create_check_constraint("ck_return_case_service_kind", "service_kind IN ('return', 'exchange')")


def downgrade():
    op.execute("UPDATE return_cases SET status = 'inspected' WHERE status IN ('replacement_shipped', 'exchanged')")
    with op.batch_alter_table("return_cases") as batch:
        batch.drop_constraint("ck_return_case_service_kind", type_="check")
        batch.drop_constraint("ck_return_case_status", type_="check")
        batch.create_check_constraint("ck_return_case_status", f"status IN {RETURN_STATES}")
        batch.drop_column("replacement_tracking_no")
        batch.drop_column("service_kind")

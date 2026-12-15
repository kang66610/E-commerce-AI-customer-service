"""Persist carrier evidence, payment verification and item return state."""

from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("orders") as batch:
        batch.add_column(sa.Column("stripe_payment_id", sa.String(100)))
        batch.add_column(sa.Column("paid_cents", sa.Integer()))
        batch.add_column(sa.Column("discount_cents", sa.Integer()))
        batch.add_column(sa.Column("payment_verified_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("payment_live", sa.Boolean()))
        batch.create_unique_constraint("uq_orders_stripe_payment_id", ["stripe_payment_id"])
    with op.batch_alter_table("shipments") as batch:
        batch.add_column(sa.Column("tracker_id", sa.String(100)))
        batch.add_column(sa.Column("provider_mode", sa.String(16)))
        batch.add_column(sa.Column("provider_updated_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("timeline_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
        batch.create_unique_constraint("uq_shipments_tracker_id", ["tracker_id"])
    op.add_column("order_items", sa.Column("category_snapshot", sa.String(64)))
    op.execute("""UPDATE order_items SET category_snapshot =
                  (SELECT category FROM products WHERE products.id = order_items.product_id)""")
    op.create_table(
        "return_cases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ticket_id", sa.Uuid(), sa.ForeignKey("tickets.id"), nullable=False, unique=True),
        sa.Column("order_item_id", sa.Uuid(), sa.ForeignKey("order_items.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("tracking_no", sa.String(60)),
        sa.Column("amount_cents", sa.Integer()),
        sa.Column("stripe_refund_id", sa.String(100), unique=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('requested', 'approved', 'rejected', 'return_shipped', 'inspected', "
                           "'refund_approved', 'refund_pending', 'refund_failed', 'refunded')", name="ck_return_case_status"),
        sa.CheckConstraint("version > 0 AND (amount_cents IS NULL OR amount_cents > 0)", name="ck_return_case_values"),
    )
    op.create_index("ix_return_case_item_status", "return_cases", ["order_item_id", "status"])
    op.create_table(
        "return_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("return_cases.id"), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint("case_id", "request_id", name="uq_return_event_request"),
    )
    # Reuse the ticket UUID for legacy cases so no database-specific UUID generator is needed.
    op.execute("""INSERT INTO return_cases (id, ticket_id, order_item_id, status, version, created_at, updated_at)
                  SELECT id, id, order_item_id, 'requested', 1, created_at, updated_at FROM tickets
                  WHERE kind = 'after_sale' AND order_item_id IS NOT NULL AND status != 'resolved'""")


def downgrade():
    op.drop_table("return_events")
    op.drop_index("ix_return_case_item_status", table_name="return_cases")
    op.drop_table("return_cases")
    op.drop_column("order_items", "category_snapshot")
    with op.batch_alter_table("shipments") as batch:
        batch.drop_constraint("uq_shipments_tracker_id", type_="unique")
        for name in ("timeline_json", "provider_updated_at", "provider_mode", "tracker_id"):
            batch.drop_column(name)
    with op.batch_alter_table("orders") as batch:
        batch.drop_constraint("uq_orders_stripe_payment_id", type_="unique")
        for name in ("payment_live", "payment_verified_at", "discount_cents", "paid_cents", "stripe_payment_id"):
            batch.drop_column(name)

"""Store reviewed outcomes for the operations dashboard."""

from alembic import op
import sqlalchemy as sa


revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "support_evaluations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("turn_id", sa.Uuid(), sa.ForeignKey("chat_turns.id"), unique=True, nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("scenario", sa.String(32), nullable=False),
        sa.Column("correct", sa.Boolean(), nullable=False),
        sa.Column("expected_escalation", sa.Boolean()),
        sa.Column("critical", sa.Boolean(), nullable=False),
        sa.Column("resolved", sa.Boolean()),
        sa.Column("repeat_contact", sa.Boolean()),
        sa.Column("expected_sku", sa.String(40)),
        sa.CheckConstraint("origin IN ('seeded', 'reviewed')", name="ck_support_evaluation_origin"),
    )
    op.create_index("ix_orders_placed_at", "orders", ["placed_at"])
    op.create_index("ix_conversations_created_at", "conversations", ["created_at"])
    op.create_index("ix_return_events_created_at", "return_events", ["created_at"])


def downgrade():
    op.drop_index("ix_return_events_created_at", table_name="return_events")
    op.drop_index("ix_conversations_created_at", table_name="conversations")
    op.drop_index("ix_orders_placed_at", table_name="orders")
    op.drop_table("support_evaluations")

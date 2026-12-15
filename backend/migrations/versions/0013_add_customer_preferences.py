"""Store customer-controlled structured preferences."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("personalization_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("preference_revision", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "customer_preferences",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("key", sa.String(24), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("source_turn_id", sa.Uuid(), sa.ForeignKey("chat_turns.id")),
        sa.Column("confidence", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("customer_id", "category", "key", name="uq_customer_preference_key"),
        sa.CheckConstraint("confidence BETWEEN 0 AND 100", name="ck_customer_preference_confidence"),
    )


def downgrade():
    op.drop_table("customer_preferences")
    op.drop_column("users", "preference_revision")
    op.drop_column("users", "personalization_enabled")

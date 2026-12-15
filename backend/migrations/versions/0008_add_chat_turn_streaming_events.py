"""Add chat turn streaming events."""

from alembic import op
import sqlalchemy as sa


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_turn_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("turn_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(16), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.CheckConstraint("event_type IN ('status', 'plan', 'node', 'delta')", name="ck_chat_turn_event_type"),
        sa.ForeignKeyConstraint(["turn_id"], ["chat_turns.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("turn_id", "seq", name="uq_turn_event_seq"),
    )
    op.create_index("ix_chat_turn_events_turn", "chat_turn_events", ["turn_id", "seq"])


def downgrade():
    op.drop_index("ix_chat_turn_events_turn", table_name="chat_turn_events")
    op.drop_table("chat_turn_events")
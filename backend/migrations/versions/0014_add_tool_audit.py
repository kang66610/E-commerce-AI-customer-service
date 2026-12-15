"""Persist tool audits and write idempotency keys."""

from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tool_calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("turn_id", sa.Uuid(), sa.ForeignKey("chat_turns.id")),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("risk", sa.String(12), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("elapsed_ms", sa.Integer(), nullable=False),
        sa.Column("cost_cents", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid()),
        sa.Column("fingerprint", sa.String(64)),
        sa.Column("result_id", sa.Uuid()),
        sa.UniqueConstraint("actor_id", "tool_name", "idempotency_key", name="uq_tool_call_idempotency"),
    )
    op.create_index("ix_tool_calls_turn", "tool_calls", ["turn_id"])
    op.create_index("ix_tool_calls_created", "tool_calls", ["created_at"])


def downgrade():
    op.drop_table("tool_calls")

"""Trace each execution attempt and attach reviewed retrieval cases to turns."""
import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat_turns", sa.Column("resolved_feedback", sa.Boolean()))
    op.add_column("chat_turns", sa.Column("regression_case", sa.JSON()))
    op.add_column("chat_turns", sa.Column("replay_result", sa.JSON()))
    op.create_table("trace_attempts",
        sa.Column("turn_id", sa.Uuid(), sa.ForeignKey("chat_turns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("attempt", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("error", sa.String(100)),
        sa.Column("issue", sa.Boolean(), nullable=False),
        sa.Column("spans", sa.JSON(), nullable=False))


def downgrade():
    op.drop_table("trace_attempts")
    for name in ("replay_result", "regression_case", "resolved_feedback"):
        op.drop_column("chat_turns", name)

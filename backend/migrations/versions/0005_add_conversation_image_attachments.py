"""Add conversation image attachments."""

from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "image_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id", "content_hash", name="uq_conversation_image_hash"),
    )
    with op.batch_alter_table("messages") as messages:
        messages.add_column(sa.Column("attachment_id", sa.Uuid(), nullable=True))
        messages.create_foreign_key("fk_messages_attachment", "image_attachments", ["attachment_id"], ["id"])


def downgrade():
    with op.batch_alter_table("messages") as messages:
        messages.drop_constraint("fk_messages_attachment", type_="foreignkey")
        messages.drop_column("attachment_id")
    op.drop_table("image_attachments")

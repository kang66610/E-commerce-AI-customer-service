"""Add pgvector knowledge chunks and retrieval logs."""

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("version_id", sa.Uuid(), sa.ForeignKey("kb_article_versions.id"), nullable=False),
        sa.Column("chunk_no", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(160)),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1024)),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.UniqueConstraint("version_id", "chunk_no", name="uq_kb_chunk_number"),
    )
    op.create_index("ix_kb_chunks_version", "kb_chunks", ["version_id"])
    op.create_table(
        "kb_retrieval_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("turn_id", sa.Uuid(), sa.ForeignKey("chat_turns.id")),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("rewritten_query", sa.Text()),
        sa.Column("topic", sa.String(24)),
        sa.Column("category", sa.String(64)),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("hit", sa.Boolean(), nullable=False),
        sa.Column("evidence_count", sa.Integer(), nullable=False),
        sa.Column("top_score", sa.Float()),
        sa.Column("rerank_score", sa.Float()),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("bm25_ms", sa.Integer(), nullable=False),
        sa.Column("vector_ms", sa.Integer(), nullable=False),
        sa.Column("rerank_ms", sa.Integer(), nullable=False),
        sa.Column("article_keys_json", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
    )
    op.create_index("ix_kb_retrieval_created", "kb_retrieval_logs", ["created_at"])
    op.create_index("ix_kb_retrieval_hit", "kb_retrieval_logs", ["hit"])


def downgrade():
    op.drop_index("ix_kb_retrieval_hit", table_name="kb_retrieval_logs")
    op.drop_index("ix_kb_retrieval_created", table_name="kb_retrieval_logs")
    op.drop_table("kb_retrieval_logs")
    op.drop_index("ix_kb_chunks_version", table_name="kb_chunks")
    op.drop_table("kb_chunks")

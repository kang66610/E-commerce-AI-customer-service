"""Add text support conversations and turns"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'conversations',
        sa.Column('customer_id', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('context_json', sa.JSON(), nullable=False),
        sa.Column('next_message_seq', sa.Integer(), nullable=False),
        sa.Column('last_message_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['customer_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_conversations_customer_activity', 'conversations', ['customer_id', 'last_message_at'], unique=False)
    op.create_table(
        'chat_turns',
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('client_message_id', sa.Uuid(), nullable=False),
        sa.Column('input_hash', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('attempt_no', sa.Integer(), nullable=False),
        sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error_code', sa.String(length=32), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name='ck_chat_turn_status'),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('conversation_id', 'client_message_id', name='uq_turn_client_message'),
    )
    op.create_index('ix_chat_turn_lease', 'chat_turns', ['status', 'lease_until'], unique=False)
    op.create_index('ix_chat_turn_queue', 'chat_turns', ['status', 'created_at'], unique=False)
    active = sa.text("status IN ('queued', 'running')")
    op.create_index('uq_conversation_active_turn', 'chat_turns', ['conversation_id'], unique=True,
                    postgresql_where=active, sqlite_where=active)
    op.create_table(
        'messages',
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('turn_id', sa.Uuid(), nullable=True),
        sa.Column('sender_user_id', sa.Uuid(), nullable=True),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('payload_json', sa.JSON(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("role IN ('customer', 'assistant', 'staff')", name='ck_message_role'),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id']),
        sa.ForeignKeyConstraint(['sender_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['turn_id'], ['chat_turns.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('conversation_id', 'seq', name='uq_conversation_message_seq'),
        sa.UniqueConstraint('turn_id', 'role', name='uq_turn_message_role'),
    )


def downgrade():
    op.drop_table('messages')
    op.drop_index('uq_conversation_active_turn', table_name='chat_turns')
    op.drop_index('ix_chat_turn_queue', table_name='chat_turns')
    op.drop_index('ix_chat_turn_lease', table_name='chat_turns')
    op.drop_table('chat_turns')
    op.drop_index('ix_conversations_customer_activity', table_name='conversations')
    op.drop_table('conversations')

"""Add support tickets and events"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'tickets',
        sa.Column('ticket_no', sa.String(length=40), nullable=False),
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('customer_id', sa.Uuid(), nullable=False),
        sa.Column('order_id', sa.Uuid(), nullable=True),
        sa.Column('source_turn_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('case_key', sa.String(length=100), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('assignee_id', sa.Uuid(), nullable=True),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('evidence_refs_json', sa.JSON(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('resolution', sa.Text(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('general', 'after_sale', 'logistics')", name='ck_ticket_kind'),
        sa.CheckConstraint("status IN ('pending', 'in_progress', 'resolved')", name='ck_ticket_status'),
        sa.CheckConstraint('version > 0', name='ck_ticket_version'),
        sa.ForeignKeyConstraint(['assignee_id'], ['users.id']),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id']),
        sa.ForeignKeyConstraint(['customer_id'], ['users.id']),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id']),
        sa.ForeignKeyConstraint(['source_turn_id'], ['chat_turns.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('source_turn_id'),
        sa.UniqueConstraint('ticket_no'),
    )
    op.create_index('ix_ticket_assignee', 'tickets', ['assignee_id', 'status'], unique=False)
    op.create_index('ix_ticket_customer', 'tickets', ['customer_id', 'ticket_no'], unique=False)
    op.create_index('ix_ticket_queue', 'tickets', ['status', 'kind', 'created_at'], unique=False)
    condition = sa.text("status IN ('pending', 'in_progress')")
    op.create_index('uq_ticket_open_case', 'tickets', ['case_key'], unique=True,
                    postgresql_where=condition, sqlite_where=condition)
    op.create_table(
        'ticket_events',
        sa.Column('ticket_id', sa.Uuid(), nullable=False),
        sa.Column('event_type', sa.String(length=16), nullable=False),
        sa.Column('actor_user_id', sa.Uuid(), nullable=True),
        sa.Column('old_status', sa.String(length=16), nullable=True),
        sa.Column('new_status', sa.String(length=16), nullable=True),
        sa.Column('message_id', sa.Uuid(), nullable=True),
        sa.Column('request_id', sa.Uuid(), nullable=True),
        sa.Column('details_json', sa.JSON(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("event_type IN ('created', 'reused', 'assigned', 'replied', 'resolved')", name='ck_ticket_event_type'),
        sa.ForeignKeyConstraint(['actor_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['message_id'], ['messages.id']),
        sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_ticket_events_time', 'ticket_events', ['ticket_id', 'created_at'], unique=False)
    condition = sa.text('request_id IS NOT NULL')
    op.create_index('uq_ticket_reply_request', 'ticket_events', ['ticket_id', 'actor_user_id', 'request_id'], unique=True,
                    postgresql_where=condition, sqlite_where=condition)
    with op.batch_alter_table('messages') as messages:
        messages.add_column(sa.Column('ticket_id', sa.Uuid(), nullable=True))
        messages.create_index(op.f('ix_messages_ticket_id'), ['ticket_id'], unique=False)
        messages.create_foreign_key('fk_messages_ticket', 'tickets', ['ticket_id'], ['id'])


def downgrade():
    op.drop_index('uq_ticket_reply_request', table_name='ticket_events')
    op.drop_index('ix_ticket_events_time', table_name='ticket_events')
    op.drop_table('ticket_events')
    with op.batch_alter_table('messages') as messages:
        messages.drop_constraint('fk_messages_ticket', type_='foreignkey')
        messages.drop_index(op.f('ix_messages_ticket_id'))
        messages.drop_column('ticket_id')
    op.drop_index('uq_ticket_open_case', table_name='tickets')
    op.drop_index('ix_ticket_queue', table_name='tickets')
    op.drop_index('ix_ticket_customer', table_name='tickets')
    op.drop_index('ix_ticket_assignee', table_name='tickets')
    op.drop_table('tickets')

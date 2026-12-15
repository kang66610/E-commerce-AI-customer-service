"""Fence chat stream attempts and add ticket queue lifecycle."""

from alembic import op
import sqlalchemy as sa


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


OLD_TICKET_STATUSES = "status IN ('pending', 'in_progress', 'resolved')"
TICKET_STATUSES = "status IN ('pending', 'in_progress', 'waiting_customer', 'resolved')"
OLD_OPEN = "status IN ('pending', 'in_progress')"
OPEN = "status IN ('pending', 'in_progress', 'waiting_customer')"
OLD_EVENTS = "event_type IN ('created', 'reused', 'assigned', 'replied', 'resolved')"
EVENTS = ("event_type IN ('created', 'reused', 'assigned', 'replied', 'resolved', 'waiting_customer', "
          "'customer_replied', 'reopened', 'priority_changed')")


def create_open_index(batch, condition):
    batch.create_index("uq_ticket_open_case", ["case_key"], unique=True,
                       postgresql_where=sa.text(condition), sqlite_where=sa.text(condition))


def upgrade():
    # Legacy progress has no trustworthy attempt identity. Original messages remain available.
    with op.batch_alter_table("chat_turn_events") as batch:
        batch.add_column(sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="0"))
    with op.batch_alter_table("chat_turn_events") as batch:
        batch.alter_column("attempt_no", server_default=None)
    with op.batch_alter_table("tickets") as batch:
        batch.add_column(sa.Column("order_item_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("handoff_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
        batch.add_column(sa.Column("priority", sa.String(8), nullable=False, server_default="normal"))
        batch.add_column(sa.Column("first_response_due_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("first_response_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("waiting_reason", sa.Text(), nullable=True))
        batch.create_foreign_key("fk_ticket_order_item", "order_items", ["order_item_id"], ["id"])
        batch.drop_constraint("ck_ticket_status", type_="check")
        batch.create_check_constraint("ck_ticket_status", TICKET_STATUSES)
        batch.create_check_constraint("ck_ticket_priority", "priority IN ('normal', 'high')")
        batch.drop_index("uq_ticket_open_case")
        create_open_index(batch, OPEN)
        batch.create_index("ix_ticket_order_case", ["customer_id", "order_id", "order_item_id", "kind", "status"])
    due = ("datetime(created_at, '+30 minutes')" if op.get_bind().dialect.name == "sqlite"
           else "created_at + INTERVAL '30 minutes'")
    op.execute(f"""UPDATE tickets SET first_response_due_at = {due},
                   first_response_at = (SELECT MIN(messages.created_at) FROM messages
                                        WHERE messages.ticket_id = tickets.id AND messages.role = 'staff')""")
    op.execute("""UPDATE tickets SET order_item_id = (SELECT id FROM order_items WHERE order_id = tickets.order_id)
                  WHERE kind = 'after_sale'
                  AND (SELECT COUNT(*) FROM order_items WHERE order_id = tickets.order_id) = 1""")
    with op.batch_alter_table("tickets") as batch:
        batch.alter_column("first_response_due_at", nullable=False)
    with op.batch_alter_table("ticket_events") as batch:
        batch.drop_constraint("ck_ticket_event_type", type_="check")
        batch.create_check_constraint("ck_ticket_event_type", EVENTS)


def downgrade():
    op.execute("UPDATE tickets SET status = 'in_progress' WHERE status = 'waiting_customer'")
    op.execute("UPDATE ticket_events SET old_status = 'in_progress' WHERE old_status = 'waiting_customer'")
    op.execute("UPDATE ticket_events SET new_status = 'in_progress' WHERE new_status = 'waiting_customer'")
    op.execute("UPDATE ticket_events SET event_type = 'replied' WHERE event_type NOT IN "
               "('created', 'reused', 'assigned', 'replied', 'resolved')")
    with op.batch_alter_table("ticket_events") as batch:
        batch.drop_constraint("ck_ticket_event_type", type_="check")
        batch.create_check_constraint("ck_ticket_event_type", OLD_EVENTS)
    with op.batch_alter_table("tickets") as batch:
        batch.drop_index("ix_ticket_order_case")
        batch.drop_index("uq_ticket_open_case")
        create_open_index(batch, OLD_OPEN)
        batch.drop_constraint("ck_ticket_status", type_="check")
        batch.create_check_constraint("ck_ticket_status", OLD_TICKET_STATUSES)
        batch.drop_constraint("ck_ticket_priority", type_="check")
        batch.drop_constraint("fk_ticket_order_item", type_="foreignkey")
        for name in ("order_item_id", "handoff_json", "priority", "first_response_due_at", "first_response_at", "waiting_reason"):
            batch.drop_column(name)
    with op.batch_alter_table("chat_turn_events") as batch:
        batch.drop_column("attempt_no")

from datetime import UTC, datetime

from sqlalchemy import select

from ..models import ChatTurn, Message


ACTIVE_TURN_STATUSES = ("queued", "running")


def get_active_turn(db, conversation_id):
    return db.scalar(select(ChatTurn).where(
        ChatTurn.conversation_id == conversation_id, ChatTurn.status.in_(ACTIVE_TURN_STATUSES)
    ))


def append_message(db, conversation, turn, role, content, payload=None, *, ticket_id=None, sender_id=None,
                   attachment_id=None):
    message = Message(conversation_id=conversation.id, seq=conversation.next_message_seq,
                      turn_id=turn.id if turn else None, role=role, text=content, payload_json=payload or {},
                      ticket_id=ticket_id, attachment_id=attachment_id,
                      sender_user_id=conversation.customer_id if role == "customer" else sender_id)
    conversation.next_message_seq += 1
    conversation.last_message_at = datetime.now(UTC)
    db.add(message)
    return message

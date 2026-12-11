from datetime import UTC, datetime
import secrets

from sqlalchemy import select

from ..models import Order, Ticket, TicketEvent


OPEN_TICKET_STATUSES = ("pending", "in_progress")
KIND_NAMES = {"general": "人工咨询", "after_sale": "售后申请", "logistics": "物流咨询"}
STATUS_NAMES = {"pending": "待受理", "in_progress": "处理中", "resolved": "已结案"}


def ticket_block(ticket):
    return {"type": "ticket", "ticket_no": ticket.ticket_no, "kind": ticket.kind, "status": ticket.status}


def open_or_reuse(db, conversation, turn, proposal):
    number = proposal.get("order_no")
    order_id = db.scalar(select(Order.id).where(
        Order.customer_id == conversation.customer_id, Order.order_no == number
    )) if number else None
    kind = proposal["kind"]
    if kind == "after_sale" and order_id is None:
        return None, False
    case_key = f"{conversation.id}:{kind}:{order_id or ''}"
    current = db.scalar(select(Ticket).where(Ticket.case_key == case_key, Ticket.status.in_(OPEN_TICKET_STATUSES))
                        .with_for_update())
    timestamp = datetime.now(UTC)
    if current is not None:
        current.updated_at = timestamp
        db.add(TicketEvent(ticket_id=current.id, event_type="reused", actor_user_id=conversation.customer_id,
                           new_status=current.status, details_json={"turn_id": str(turn.id)}))
        return current, False
    ticket = Ticket(ticket_no=f"TK{timestamp:%y%m%d%H%M%S}{secrets.token_hex(5).upper()}",
                    conversation_id=conversation.id, customer_id=conversation.customer_id,
                    order_id=order_id, source_turn_id=turn.id, kind=kind, case_key=case_key,
                    summary=proposal["summary"][:2000], evidence_refs_json=proposal.get("citations", []),
                    updated_at=timestamp)
    db.add(ticket)
    db.flush()
    db.add(TicketEvent(ticket_id=ticket.id, event_type="created", actor_user_id=conversation.customer_id,
                       new_status=ticket.status))
    return ticket, True

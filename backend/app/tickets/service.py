from datetime import UTC, datetime, timedelta
import secrets

from sqlalchemy import or_, select

from ..after_sales import exchange_eligibility, return_eligibility
from ..models import Message, Order, OrderItem, ReturnCase, Ticket, TicketEvent


OPEN_TICKET_STATUSES = ("pending", "in_progress", "waiting_customer")
KIND_NAMES = {"general": "人工咨询", "after_sale": "售后申请", "logistics": "物流咨询"}
STATUS_NAMES = {"pending": "待受理", "in_progress": "处理中", "waiting_customer": "等待顾客补充", "resolved": "已结案"}
FIRST_RESPONSE_MINUTES = {"normal": 30, "high": 10}


class TicketProposalRejected(ValueError):
    pass


def response_deadline(created_at, priority):
    return created_at + timedelta(minutes=FIRST_RESPONSE_MINUTES[priority])


def conversation_tickets(conversation_id, customer_id):
    linked_message = select(Message.id).where(Message.conversation_id == conversation_id,
                                              Message.ticket_id == Ticket.id).exists()
    return select(Ticket).where(Ticket.customer_id == customer_id,
                                or_(Ticket.conversation_id == conversation_id, linked_message))


def active_case(ticket):
    query = select(Ticket).where(Ticket.status.in_(OPEN_TICKET_STATUSES))
    if ticket.kind == "after_sale":
        return query.where(Ticket.kind == ticket.kind, Ticket.customer_id == ticket.customer_id,
                           Ticket.order_id == ticket.order_id, Ticket.order_item_id == ticket.order_item_id)
    return query.where(Ticket.case_key == ticket.case_key)


def ticket_block(ticket):
    return {"type": "ticket", "ticket_no": ticket.ticket_no, "kind": ticket.kind, "status": ticket.status}


def open_or_reuse(db, conversation, turn, proposal):
    number = proposal.get("order_no")
    kind = proposal["kind"]
    service_kind = proposal.get("service_kind", "return")
    if service_kind == "exchange" and (kind != "after_sale" or not proposal.get("item_sku")):
        raise TicketProposalRejected("请先确认需要换货的订单商品。")
    order_query = select(Order.id).where(Order.customer_id == conversation.customer_id, Order.order_no == number)
    # Serialize opening and reopening for one order, including submissions from different chats.
    order_id = db.scalar(order_query.with_for_update() if kind == "after_sale" else order_query) if number else None
    if kind == "after_sale" and order_id is None:
        return None, False
    if service_kind == "exchange" and (not order_id or db.get(Order, order_id).status != "delivered"):
        raise TicketProposalRejected("换货需要关联顾客名下已经签收的订单。请核对换货商品和订单号。")
    timestamp = datetime.now(UTC)
    item_id = None
    if kind == "after_sale":
        items = select(OrderItem.id).where(OrderItem.order_id == order_id)
        if sku := proposal.get("item_sku"):
            items = items.where(OrderItem.sku_snapshot == sku)
        matches = db.scalars(items.limit(2)).all()
        if len(matches) != 1:
            return None, False
        item_id = matches[0]
    if proposal.get("recheck_eligibility"):
        if service_kind == "exchange":
            decision = exchange_eligibility(conversation.customer_id, number, sku, db=db, lock_stock=True)
        else:
            decision = return_eligibility(conversation.customer_id, number, sku, db=db)
        if not decision or decision["decision"] != "eligible":
            raise TicketProposalRejected("售后条件已变化，请重新查询资格后确认。")
    case_key = (f"{kind}:{order_id}:{item_id}" if item_id
                else f"{conversation.id}:{kind}:{order_id or ''}")
    ticket = Ticket(conversation_id=conversation.id, customer_id=conversation.customer_id, order_id=order_id,
                    order_item_id=item_id, kind=kind, case_key=case_key)
    current = db.scalar(active_case(ticket).order_by(Ticket.created_at, Ticket.id).limit(1).with_for_update())
    if current is None and item_id is not None:
        current = db.scalar(select(Ticket).join(ReturnCase, ReturnCase.ticket_id == Ticket.id).where(
            Ticket.customer_id == conversation.customer_id, ReturnCase.order_item_id == item_id,
            ReturnCase.status.not_in(("rejected", "refunded", "exchanged")),
        ).order_by(Ticket.created_at, Ticket.id).limit(1).with_for_update())
    if current is None and item_id is not None and service_kind == "return":
        # A historical order-level ticket can safely stand in for the only item.
        order_items = db.scalars(select(OrderItem.id).where(OrderItem.order_id == order_id).limit(2)).all()
        if len(order_items) == 1:
            legacy = Ticket(kind=kind, customer_id=conversation.customer_id, order_id=order_id)
            current = db.scalar(active_case(legacy).order_by(Ticket.created_at, Ticket.id).limit(1).with_for_update())
            if current is not None:
                current.order_item_id = item_id
    if current is not None:
        if item_id and (current.return_case.service_kind if current.return_case else "return") != service_kind:
            raise TicketProposalRejected(f"该商品已有处理中售后工单 {current.ticket_no}。如需变更售后方式，请在该工单联系人工。")
        if item_id and current.return_case is None:
            current.return_case = ReturnCase(order_item_id=item_id, service_kind=service_kind)
        current.updated_at = timestamp
        db.add(TicketEvent(ticket_id=current.id, event_type="reused", actor_user_id=conversation.customer_id,
                           new_status=current.status, details_json={"turn_id": str(turn.id)}))
        return current, False
    ticket.ticket_no = f"TK{timestamp:%y%m%d%H%M%S}{secrets.token_hex(5).upper()}"
    ticket.source_turn_id = turn.id
    ticket.summary = proposal["summary"][:2000]
    ticket.evidence_refs_json = proposal.get("citations", [])
    ticket.handoff_json = proposal.get("handoff", {})
    ticket.created_at = timestamp
    ticket.updated_at = timestamp
    ticket.first_response_due_at = response_deadline(timestamp, "normal")
    if item_id is not None:
        ticket.return_case = ReturnCase(order_item_id=item_id, service_kind=service_kind)
    db.add(ticket)
    db.flush()
    db.add(TicketEvent(ticket_id=ticket.id, event_type="created", actor_user_id=conversation.customer_id,
                       new_status=ticket.status))
    return ticket, True

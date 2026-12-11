from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from flask import Blueprint, abort, g
from pydantic import Field
from sqlalchemy import or_, select

from ..auth import require_roles
from ..chat.storage import append_message
from ..db import get_db
from ..http import Input, filter_value, page, read_input, search_pattern
from ..models import Conversation, Message, Ticket, TicketEvent, User
from ..orders import date_json
from .service import KIND_NAMES, OPEN_TICKET_STATUSES, ticket_block


customer_tickets = Blueprint("customer_tickets", __name__, url_prefix="/api/v1/tickets")
staff_tickets = Blueprint("staff_tickets", __name__, url_prefix="/api/v1/staff")
STATUSES = {*OPEN_TICKET_STATUSES, "resolved"}


class TicketAction(Input):
    action: Literal["claim", "assign", "resolve"]
    expected_version: int = Field(ge=1, strict=True)
    assignee_id: UUID | None = None
    resolution: str | None = Field(default=None, min_length=1, max_length=2000)


class ReplyInput(Input):
    request_id: UUID
    text: str = Field(min_length=1, max_length=2000)


@customer_tickets.before_request
@require_roles("customer")
def check_customer():
    pass


@staff_tickets.before_request
@require_roles("staff", "admin")
def check_staff():
    pass


def ticket_json(ticket, detailed=False):
    data = {"ticket_no": ticket.ticket_no, "kind": ticket.kind, "status": ticket.status, "version": ticket.version,
            "created_at": date_json(ticket.created_at), "updated_at": date_json(ticket.updated_at),
            "summary": ticket.summary if detailed else f"待受理的{KIND_NAMES[ticket.kind]}"}
    if detailed:
        data.update(conversation_id=str(ticket.conversation_id), resolution=ticket.resolution,
                    resolved_at=date_json(ticket.resolved_at), evidence=ticket.evidence_refs_json,
                    order_no=ticket.order.order_no if ticket.order else None,
                    assignee_name=ticket.assignee.display_name if ticket.assignee else None,
                    assignee_id=str(ticket.assignee_id) if ticket.assignee_id else None)
    return data


def scoped_ticket(number, customer=False):
    query = select(Ticket).where(Ticket.ticket_no == number.upper())
    if customer:
        query = query.where(Ticket.customer_id == g.user.id)
    elif g.user.role != "admin":
        query = query.where(or_(Ticket.status == "pending", Ticket.assignee_id == g.user.id))
    ticket = get_db().scalar(query)
    if ticket is None:
        abort(404, description="未找到该工单。")
    return ticket


def lock_ticket(number, customer=False):
    db = get_db()
    query = select(Ticket.id, Ticket.conversation_id).where(Ticket.ticket_no == number.upper())
    if customer:
        query = query.where(Ticket.customer_id == g.user.id)
    reference = db.execute(query).one_or_none()
    if reference is None:
        abort(404, description="未找到该工单。")
    # All message writers lock the conversation before the ticket.
    conversation = db.get(Conversation, reference.conversation_id, with_for_update=True)
    ticket = db.get(Ticket, reference.id, with_for_update=True)
    return conversation, ticket


def ticket_page(query, customer=False):
    status = filter_value("status", STATUSES)
    kind = filter_value("kind", KIND_NAMES)
    query = query.where(search_pattern(Ticket.ticket_no))
    if status:
        query = query.where(Ticket.status == status)
    if kind:
        query = query.where(Ticket.kind == kind)
    rows, cursor = page(query, Ticket.ticket_no, descending=True)
    return {"items": [ticket_json(ticket, customer or g.user.role == "admin" or ticket.assignee_id == g.user.id)
                      for ticket in rows], "next_cursor": cursor}


def ticket_messages(ticket):
    rows = get_db().scalars(select(Message).where(Message.ticket_id == ticket.id).order_by(Message.seq))
    return [{"id": str(row.id), "role": row.role, "text": row.text, "created_at": date_json(row.created_at)} for row in rows]


def event_history(ticket):
    rows = get_db().scalars(select(TicketEvent).where(TicketEvent.ticket_id == ticket.id)
                            .order_by(TicketEvent.created_at, TicketEvent.id))
    return [{"id": str(row.id), "type": row.event_type, "old_status": row.old_status, "new_status": row.new_status,
             "created_at": date_json(row.created_at)} for row in rows]


def conflict(code, message):
    return {"error": {"code": code, "message": message}, "request_id": g.request_id}, 409


@customer_tickets.get("")
def customer_list():
    return ticket_page(select(Ticket).where(Ticket.customer_id == g.user.id), customer=True)


@customer_tickets.get("/<ticket_no>")
def customer_detail(ticket_no):
    ticket = scoped_ticket(ticket_no, customer=True)
    return {**ticket_json(ticket, detailed=True), "events": event_history(ticket)}


@staff_tickets.get("/tickets")
def staff_list():
    query = select(Ticket)
    if g.user.role != "admin":
        query = query.where(or_(Ticket.status == "pending", Ticket.assignee_id == g.user.id))
    return ticket_page(query)


@staff_tickets.get("/tickets/<ticket_no>")
def staff_detail(ticket_no):
    ticket = scoped_ticket(ticket_no)
    detailed = g.user.role == "admin" or ticket.assignee_id == g.user.id
    return {**ticket_json(ticket, detailed), "messages": ticket_messages(ticket) if detailed else [],
            "events": event_history(ticket) if detailed else []}


@staff_tickets.get("/ticket-assignees")
@require_roles("admin")
def available_staff():
    rows, cursor = page(select(User).where(User.role == "staff", User.is_active), User.login_name)
    return {"items": [{"id": str(row.id), "name": row.display_name} for row in rows], "next_cursor": cursor}


def actor_can_handle(ticket):
    return g.user.role == "admin" or ticket.assignee_id == g.user.id


@staff_tickets.post("/tickets/<ticket_no>/actions")
def ticket_action(ticket_no):
    data = read_input(TicketAction)
    db = get_db()
    conversation, ticket = lock_ticket(ticket_no)
    if data.action == "claim" and g.user.role != "staff":
        abort(403, description="请指派一位客服受理该工单。")
    if data.action == "assign" and g.user.role != "admin":
        abort(403, description="只有管理员可以指派工单。")
    if data.action == "resolve" and not actor_can_handle(ticket):
        abort(404, description="未找到该工单。")
    if ticket.version != data.expected_version:
        return conflict("VERSION_CONFLICT", "该工单已被其他人更新，请刷新后重试。")
    previous = ticket.status
    now = datetime.now(UTC)
    if data.action == "claim":
        if previous != "pending":
            return conflict("TICKET_ALREADY_CLAIMED", "该工单已被受理。")
        ticket.assignee_id = g.user.id
    elif data.action == "assign":
        assignee = db.get(User, data.assignee_id) if data.assignee_id else None
        if assignee is None or not assignee.is_active or assignee.role != "staff":
            abort(400, description="请选择有效的客服账号。")
        if previous not in OPEN_TICKET_STATUSES:
            return conflict("TICKET_CLOSED", "该工单已结案。")
        if ticket.assignee_id == assignee.id:
            return ticket_json(ticket, detailed=True)
        ticket.assignee_id = assignee.id
    else:
        if previous != "in_progress":
            return conflict("TICKET_NOT_IN_PROGRESS", "请先受理工单再结案。")
        if data.resolution is None:
            abort(400, description="请填写处理结果。")
        ticket.status, ticket.resolution, ticket.resolved_at = "resolved", data.resolution, now

    if data.action == "resolve":
        event_type, role = "resolved", "staff"
        content = f"工单 {ticket.ticket_no} 已结案。\n{data.resolution}"
    else:
        ticket.status = "in_progress"
        event_type, role = "assigned", "assistant"
        content = f"工单 {ticket.ticket_no} 已由人工客服{'接手' if previous == 'pending' else '改派处理'}。"
    ticket.version += 1
    ticket.updated_at = now
    message = append_message(db, conversation, None, role, content, {"blocks": [ticket_block(ticket)]},
                             ticket_id=ticket.id, sender_id=g.user.id if role == "staff" else None)
    db.flush()
    db.add(TicketEvent(ticket_id=ticket.id, event_type=event_type, actor_user_id=g.user.id,
                       old_status=previous, new_status=ticket.status, message_id=message.id,
                       details_json={"assignee_id": str(ticket.assignee_id)}))
    db.commit()
    return ticket_json(ticket, detailed=True)


def reply(ticket_no, customer):
    data = read_input(ReplyInput)
    db = get_db()
    conversation, ticket = lock_ticket(ticket_no, customer=customer)
    if not customer and not actor_can_handle(ticket):
        abort(404, description="未找到该工单。")
    event = db.scalar(select(TicketEvent).where(TicketEvent.ticket_id == ticket.id,
                      TicketEvent.actor_user_id == g.user.id, TicketEvent.request_id == data.request_id))
    if event is not None:
        previous = db.get(Message, event.message_id)
        if previous.text != data.text:
            return conflict("IDEMPOTENCY_CONFLICT", "该回复编号已用于另一条消息。")
        return {"message_id": str(previous.id)}
    if ticket.status not in OPEN_TICKET_STATUSES or (not customer and ticket.status != "in_progress"):
        return conflict("TICKET_REPLY_UNAVAILABLE", "当前工单状态无法新增回复。")
    message = append_message(db, conversation, None, "customer" if customer else "staff", data.text,
                             {"blocks": [ticket_block(ticket)]}, ticket_id=ticket.id, sender_id=g.user.id)
    ticket.updated_at = datetime.now(UTC)
    db.flush()
    db.add(TicketEvent(ticket_id=ticket.id, event_type="replied", actor_user_id=g.user.id, message_id=message.id,
                       request_id=data.request_id, new_status=ticket.status))
    db.commit()
    return {"message_id": str(message.id)}, 201


@customer_tickets.post("/<ticket_no>/replies")
def customer_reply(ticket_no):
    return reply(ticket_no, customer=True)


@staff_tickets.post("/tickets/<ticket_no>/replies")
def staff_reply(ticket_no):
    return reply(ticket_no, customer=False)

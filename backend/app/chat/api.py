from datetime import UTC, datetime
from hashlib import sha256
import json
from time import monotonic, sleep
from uuid import UUID

from flask import Blueprint, Response, abort, current_app, g, request, stream_with_context
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import require_roles
from ..db import get_db
from ..http import Input, read_input
from ..models import ChatTurn, ChatTurnEvent, Conversation, ImageAttachment, Message, Ticket
from ..orders import date_json
from ..models import TraceAttempt
from ..tickets.api import ticket_json
from ..tickets.service import conversation_tickets, open_or_reuse, ticket_block
from .images import InvalidImage, MAX_IMAGE_BYTES, normalize_image
from .storage import append_message, get_active_turn


chat = Blueprint("chat", __name__, url_prefix="/api/v1/conversations")


class Feedback(Input):
    resolved: StrictBool


class HandoffInput(Input):
    client_message_id: UUID


class TurnInput(Input):
    confirmation_id: UUID | None = None
    client_message_id: UUID
    text: str = Field(default="", max_length=2000)
    attachment_id: UUID | None = None

    @model_validator(mode="after")
    def needs_content(self):
        if "\x00" in self.text or not (self.text or self.attachment_id):
            raise ValueError("请输入消息或上传图片")
        return self


@chat.before_request
@require_roles("customer")
def check_customer():
    pass


def find_conversation(conversation_id, lock=False):
    query = select(Conversation).where(Conversation.id == conversation_id, Conversation.customer_id == g.user.id)
    row = get_db().scalar(query.with_for_update() if lock else query)
    if row is None:
        abort(404, description="未找到该会话。")
    return row


def conversation_json(row):
    return {"conversation_id": str(row.id), "title": row.title,
            "last_message_at": date_json(row.last_message_at), "created_at": date_json(row.created_at)}


def turn_json(db, turn):
    message_ids = dict(db.execute(select(Message.role, Message.id).where(Message.turn_id == turn.id)).all())
    return {"turn_id": str(turn.id), "status": turn.status, "user_message_id": str(message_ids["customer"]),
            "assistant_message_id": str(message_ids["assistant"]) if "assistant" in message_ids else None,
            "error_code": turn.error_code}


def conflict(code, message, turn):
    return {"error": {"code": code, "message": message, "details": {"turn_id": str(turn.id)}},
            "request_id": g.request_id}, 409


@chat.get("")
def conversations():
    db = get_db()
    activity = func.coalesce(Conversation.last_message_at, Conversation.created_at)
    query = (select(Conversation).where(Conversation.customer_id == g.user.id)
             .order_by(activity.desc(), Conversation.id.desc()))
    cursor = request.args.get("cursor")
    if cursor:
        try:
            boundary = find_conversation(UUID(cursor))
        except ValueError:
            abort(400, description="无效的会话游标。")
        timestamp = boundary.last_message_at or boundary.created_at
        query = query.where((activity < timestamp) | ((activity == timestamp) & (Conversation.id < boundary.id)))
    rows = list(db.scalars(query.limit(21)))
    return {"items": [conversation_json(row) for row in rows[:20]],
            "next_cursor": str(rows[19].id) if len(rows) > 20 else None}


@chat.post("")
def create_conversation():
    db = get_db()
    row = Conversation(customer_id=g.user.id)
    db.add(row)
    db.commit()
    return {**conversation_json(row), "active_turn_id": None}, 201


@chat.get("/<uuid:conversation_id>")
def conversation_detail(conversation_id):
    row = find_conversation(conversation_id)
    db = get_db()
    turn = get_active_turn(db, row.id)
    latest = db.scalar(select(ChatTurn).join(Message, Message.turn_id == ChatTurn.id)
                       .where(ChatTurn.conversation_id == row.id, Message.role == "customer")
                       .order_by(Message.seq.desc()).limit(1))
    return {**conversation_json(row), "active_turn_id": str(turn.id) if turn else None,
            "latest_turn": turn_json(db, latest) if latest else None}


def attachment_json(row):
    return {"attachment_id": str(row.id), "width": row.width, "height": row.height}


def find_attachment(db, conversation_id, attachment_id):
    row = db.scalar(select(ImageAttachment).where(ImageAttachment.id == attachment_id,
                                                  ImageAttachment.conversation_id == conversation_id))
    if row is None:
        abort(404, description="未找到该图片。")
    return row


@chat.post("/<uuid:conversation_id>/attachments")
def upload_image(conversation_id):
    find_conversation(conversation_id)
    request.max_content_length = MAX_IMAGE_BYTES + 64 * 1024
    item = request.files.get("image")
    data = item.stream.read(MAX_IMAGE_BYTES + 1) if item else b""
    if len(data) > MAX_IMAGE_BYTES:
        abort(413, description="图片大小需在 5 MB 以内。")
    try:
        content, width, height = normalize_image(data)
    except InvalidImage as error:
        abort(400, description=str(error))
    find_conversation(conversation_id, lock=True)
    db = get_db()
    digest = sha256(content).hexdigest()
    existing = db.scalar(select(ImageAttachment).where(ImageAttachment.conversation_id == conversation_id,
                                                        ImageAttachment.content_hash == digest))
    if existing is not None:
        return attachment_json(existing)
    row = ImageAttachment(conversation_id=conversation_id, content_hash=digest,
                          content=content, width=width, height=height)
    db.add(row)
    db.commit()
    return attachment_json(row), 201


@chat.get("/<uuid:conversation_id>/attachments/<uuid:attachment_id>")
def preview_image(conversation_id, attachment_id):
    find_conversation(conversation_id)
    row = find_attachment(get_db(), conversation_id, attachment_id)
    return Response(row.content, mimetype="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})


@chat.get("/<uuid:conversation_id>/messages")
def messages(conversation_id):
    row = find_conversation(conversation_id)
    after_seq = request.args.get("after_seq", 0, type=int)
    limit = request.args.get("limit", 50, type=int)
    if after_seq < 0 or not 1 <= limit <= 100:
        abort(400, description="无效的消息分页参数。")
    query = select(Message).where(Message.conversation_id == row.id, Message.seq > after_seq)
    ticket_ref = request.args.get("ticket_id", "")
    if ticket_ref:
        try:
            ticket_id = UUID(ticket_ref)
        except ValueError:
            abort(400, description="无效的工单编号。")
        if get_db().scalar(conversation_tickets(row.id, g.user.id).where(Ticket.id == ticket_id)) is None:
            abort(404, description="未找到该工单。")
        query = query.where(Message.ticket_id == ticket_id)
    rows = list(get_db().scalars(query.order_by(Message.seq).limit(limit + 1)))
    feedback = dict(get_db().execute(select(ChatTurn.id, ChatTurn.resolved_feedback).where(
        ChatTurn.id.in_([item.turn_id for item in rows if item.role == "assistant"]))).all())
    items = [{"id": str(item.id), "seq": item.seq, "turn_id": str(item.turn_id) if item.turn_id else None,
              "feedback": feedback.get(item.turn_id) if item.role == "assistant" else None,
              "ticket_id": str(item.ticket_id) if item.ticket_id else None,
              "attachment_id": str(item.attachment_id) if item.attachment_id else None,
              "role": item.role, "text": item.text, "payload": item.payload_json, "created_at": date_json(item.created_at)}
             for item in rows[:limit]]
    return {"items": items, "next_after_seq": items[-1]["seq"] if items else after_seq,
            "has_more": len(rows) > limit}


@chat.get("/<uuid:conversation_id>/tickets")
def linked_tickets(conversation_id):
    row = find_conversation(conversation_id)
    rows = get_db().scalars(conversation_tickets(row.id, g.user.id).order_by(Ticket.created_at.desc()))
    return {"items": [ticket_json(ticket, detailed=True) for ticket in rows]}


@chat.put("/<uuid:conversation_id>/turns/<uuid:turn_id>/feedback")
def feedback(conversation_id, turn_id):
    conversation = find_conversation(conversation_id)
    body = read_input(Feedback)
    db = get_db()
    turn = db.scalar(select(ChatTurn).where(ChatTurn.id == turn_id,
                     ChatTurn.conversation_id == conversation.id).with_for_update())
    if not turn:
        abort(404)
    if turn.status != "completed":
        abort(409, description="请等待本轮回复完成。")
    turn.resolved_feedback = body.resolved
    db.commit()
    return {"resolved": body.resolved}


@chat.post("/<uuid:conversation_id>/handoff")
def handoff(conversation_id):
    body = read_input(HandoffInput)
    conversation = find_conversation(conversation_id, lock=True)
    db = get_db()
    digest = sha256(b"\x00handoff").hexdigest()
    previous = db.scalar(select(ChatTurn).where(ChatTurn.conversation_id == conversation.id,
                                               ChatTurn.client_message_id == body.client_message_id))
    if previous:
        if previous.input_hash != digest:
            return conflict("IDEMPOTENCY_CONFLICT", "该消息编号已使用。", previous)
        return turn_json(db, previous)
    now = datetime.now(UTC)
    active = db.scalar(select(ChatTurn).where(ChatTurn.conversation_id == conversation.id,
                       ChatTurn.status.in_(("queued", "running"))).with_for_update())
    if active:
        previous_trace = db.get(TraceAttempt, (active.id, active.attempt_no), with_for_update=True)
        if previous_trace and previous_trace.outcome == "running":
            previous_trace.outcome, previous_trace.issue = "superseded", True
        active.status, active.error_code = "failed", "HUMAN_HANDOFF"
        active.finished_at, active.lease_until = now, None
        db.flush()
    summary = db.scalar(select(Message.text).where(Message.conversation_id == conversation.id,
                        Message.role == "customer").order_by(Message.seq.desc()).limit(1))
    turn = ChatTurn(conversation_id=conversation.id, client_message_id=body.client_message_id,
                    input_hash=digest, status="completed", started_at=now, finished_at=now)
    db.add(turn)
    db.flush()
    if conversation.next_message_seq == 1:
        conversation.title = "人工咨询"
    conversation.context_json = {k: v for k, v in conversation.context_json.items() if not k.endswith("pending")}
    append_message(db, conversation, turn, "customer", "转人工")
    ticket, created = open_or_reuse(db, conversation, turn, {"kind": "general",
        "summary": summary or "顾客请求人工服务", "handoff": {"direct": True}})
    message = "已转人工，" if created else "已关联现有人工工单。"
    append_message(db, conversation, turn, "assistant", f"{message}工单 {ticket.ticket_no} 正在等待客服处理。",
                   {"blocks": [ticket_block(ticket)], "trace": {"action": "general",
                   "ticket_no": ticket.ticket_no, "router": "direct"}}, ticket_id=ticket.id)
    db.flush()
    db.add(TraceAttempt(turn_id=turn.id, attempt=0, started_at=now, outcome="completed",
          issue=False, spans=[{"name": "handoff", "status": "ok", "offset_ms": 0,
          "ms": round((datetime.now(UTC)-now).total_seconds()*1000)}]))
    response = turn_json(db, turn)
    db.commit()
    return response


@chat.post("/<uuid:conversation_id>/turns")
def submit(conversation_id):
    body = read_input(TurnInput)
    conversation = find_conversation(conversation_id, lock=True)
    db = get_db()
    serialized = body.text
    if body.attachment_id:
        find_attachment(db, conversation.id, body.attachment_id)
        serialized = "\x00" + json.dumps([str(body.attachment_id), body.text], ensure_ascii=False)
    if body.confirmation_id:
        serialized += "\x00" + str(body.confirmation_id)
    digest = sha256(serialized.encode("utf-8")).hexdigest()
    previous = db.scalar(select(ChatTurn).where(
        ChatTurn.conversation_id == conversation.id, ChatTurn.client_message_id == body.client_message_id))
    if previous is not None:
        if previous.input_hash != digest:
            return conflict("IDEMPOTENCY_CONFLICT", "该消息编号已用于另一条消息。", previous)
        return turn_json(db, previous)
    pending = get_active_turn(db, conversation.id)
    if pending is not None:
        return conflict("TURN_IN_PROGRESS", "上一条消息正在处理。", pending)

    if body.confirmation_id:
        prompt = conversation.context_json.get("pending") or {}
        if (prompt.get("kind") != "action_confirm" or prompt.get("prompt_turn_id") != str(body.confirmation_id)
                or prompt.get("expected") != body.text or body.attachment_id
                or datetime.fromisoformat(prompt["expires_at"]) <= datetime.now(UTC)):
            abort(409, description="操作确认已失效，请重新发起。")
    turn = ChatTurn(conversation_id=conversation.id, client_message_id=body.client_message_id, input_hash=digest)
    db.add(turn)
    db.flush()
    if conversation.next_message_seq == 1:
        conversation.title = " ".join(body.text.split())[:36] or "图片找商品"
    append_message(db, conversation, turn, "customer", body.text, attachment_id=body.attachment_id)
    db.commit()
    return turn_json(db, turn), 202


@chat.get("/<uuid:conversation_id>/turns/<uuid:turn_id>")
def turn_detail(conversation_id, turn_id):
    conversation = find_conversation(conversation_id)
    db = get_db()
    turn = db.scalar(select(ChatTurn).where(ChatTurn.id == turn_id, ChatTurn.conversation_id == conversation.id))
    if turn is None:
        abort(404, description="未找到该对话回合。")
    return turn_json(db, turn)


@chat.get("/<uuid:conversation_id>/turns/<uuid:turn_id>/events")
def turn_events(conversation_id, turn_id):
    conversation = find_conversation(conversation_id)
    engine = current_app.extensions["db_engine"]
    with Session(engine) as db:
        turn = db.scalar(select(ChatTurn).where(ChatTurn.id == turn_id, ChatTurn.conversation_id == conversation.id))
        if turn is None:
            abort(404, description="未找到该对话回合。")
    try:
        cursor = int(request.headers.get("Last-Event-ID") or request.args.get("after_seq", "0"))
    except ValueError:
        cursor = 0
    # Release the request-scoped session so the long-lived stream does not hold a pooled connection.
    get_db().close()

    def generate():
        last = max(cursor, 0)
        previous_attempt = None
        deadline = monotonic() + 120
        heartbeat = monotonic()
        while monotonic() < deadline:
            with Session(engine) as db:
                state = db.execute(select(ChatTurn.status, ChatTurn.error_code, ChatTurn.attempt_no, ChatTurn.lease_until)
                                   .where(ChatTurn.id == turn_id)).one()
                active = (state.status == "running" and state.lease_until is not None
                          and state.lease_until.replace(tzinfo=state.lease_until.tzinfo or UTC) > datetime.now(UTC))
                attempt = state.attempt_no if active or state.status == "completed" else 0
                events = list(db.scalars(select(ChatTurnEvent).where(
                    ChatTurnEvent.turn_id == turn_id, ChatTurnEvent.attempt_no == attempt, ChatTurnEvent.seq > last
                ).order_by(ChatTurnEvent.seq).limit(60))) if attempt else []
            if previous_attempt != attempt:
                previous_attempt = attempt
                yield f"event: attempt\ndata: {json.dumps({'attempt': attempt})}\n\n"
            for event in events:
                last = event.seq
                yield f"id: {event.seq}\nevent: {event.event_type}\ndata: {json.dumps(event.payload_json, ensure_ascii=False)}\n\n"
            if state.status in ("completed", "failed") and not events:
                yield f"event: done\ndata: {json.dumps({'status': state.status, 'error_code': state.error_code})}\n\n"
                return
            if not events:
                if monotonic() - heartbeat >= 15:
                    heartbeat = monotonic()
                    yield ": keep-alive\n\n"
                sleep(0.12)

    return Response(stream_with_context(generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

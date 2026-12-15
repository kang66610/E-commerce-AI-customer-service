from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from flask import abort, g
from pydantic import Field
from sqlalchemy import func, select

from .chat.storage import append_message
from .http import Input
from .models import ReturnCase, ReturnEvent, Ticket
from .orders import date_json


RETURN_LABELS = {
    "requested": "待审核", "approved": "已批准，等待寄回", "rejected": "退货申请未通过",
    "return_shipped": "已登记寄回，等待验收", "inspected": "退货已验收",
    "refund_approved": "退款已审批，等待支付平台回执", "refund_pending": "支付平台处理中",
    "refund_failed": "支付平台反馈退款失败", "refunded": "退款成功",
    "replacement_shipped": "换货商品已寄出", "exchanged": "换货已完成",
}
EXCHANGE_LABELS = {"approved": "换货已批准，等待寄回", "rejected": "换货申请未通过", "inspected": "验收通过，等待换货商品发出"}
RESERVING_STATES = ("refund_approved", "refund_pending", "refund_failed", "refunded")
REFUND_STATES = {"pending": "refund_pending", "requires_action": "refund_pending",
                 "failed": "refund_failed", "canceled": "refund_failed", "succeeded": "refunded"}


class CustomerShipment(Input):
    expected_version: int = Field(ge=1, strict=True)
    request_id: UUID
    tracking_no: str = Field(min_length=4, max_length=60, pattern=r"^[A-Za-z0-9-]+$")


class ReturnAction(Input):
    action: Literal["approve_return", "reject_return", "accept_inspection", "reject_inspection", "approve_refund", "sync_refund",
                    "ship_replacement", "complete_exchange"]
    expected_version: int = Field(ge=1, strict=True)
    request_id: UUID
    amount_cents: int | None = Field(default=None, gt=0, le=2_000_000_000, strict=True)
    refund_reference: str | None = Field(default=None, max_length=100, pattern=r"^re_[A-Za-z0-9]+$")
    note: str | None = Field(default=None, min_length=1, max_length=500)
    tracking_no: str | None = Field(default=None, min_length=4, max_length=60, pattern=r"^[A-Za-z0-9-]+$")


def return_label(case):
    if case.service_kind == "exchange" and case.status in EXCHANGE_LABELS:
        return EXCHANGE_LABELS[case.status]
    return RETURN_LABELS[case.status]


def return_json(case, internal=False):
    if case is None:
        return None
    data = {"id": str(case.id), "status": case.status, "label": return_label(case), "service_kind": case.service_kind,
            "version": case.version, "tracking_no": case.tracking_no, "amount_cents": case.amount_cents,
            "replacement_tracking_no": case.replacement_tracking_no,
            "updated_at": date_json(case.updated_at)}
    if internal:
        data["refund_reference"] = case.stripe_refund_id
    return data


def lock_return(db, ticket):
    case = db.scalar(select(ReturnCase).where(ReturnCase.ticket_id == ticket.id).with_for_update())
    if case is None:
        abort(404, description="该工单没有关联可处理的售后商品。")
    return case


def replay_return(db, case, data):
    encoded = data.model_dump_json()
    digest = sha256(encoded.encode()).hexdigest()
    previous = db.scalar(select(ReturnEvent).where(ReturnEvent.case_id == case.id, ReturnEvent.request_id == data.request_id))
    if previous and (previous.actor_id != g.user.id or previous.input_hash != digest):
        abort(409, description="该操作编号已用于另一项售后操作。")
    return digest, previous is not None


def require_return_state(case, allowed):
    if case.status not in allowed:
        abort(409, description="该操作不适用于当前售后状态。")


def approve_refund(db, ticket, case, amount):
    require_return_state(case, {"inspected"})
    order, item = ticket.order, ticket.order_item
    if not order or not item or not order.stripe_payment_id or not order.paid_cents:
        abort(409, description="请先核实订单实付记录。")
    if amount is None:
        abort(400, description="请填写退款金额。")
    recently = (select(func.coalesce(func.sum(ReturnCase.amount_cents), 0))
                .join(Ticket, Ticket.id == ReturnCase.ticket_id)
                .where(Ticket.order_id == order.id, ReturnCase.id != case.id, ReturnCase.status.in_(RESERVING_STATES)))
    allotted = db.scalar(recently)
    item_allotted = db.scalar(recently.where(ReturnCase.order_item_id == item.id))
    # Round down the item's share of any order-wide discount.
    item_cap = (item.quantity * item.unit_price_cents * order.paid_cents) // order.total_cents
    if amount + allotted > order.paid_cents or amount + item_allotted > item_cap:
        abort(409, description="退款金额超过该订单或商品的可退实付金额。")
    case.amount_cents = amount


def verified_refund(ticket, case, reference, receipt):
    require_return_state(case, {"refund_approved", "refund_pending", "refund_failed", "refunded"})
    order = ticket.order
    details = receipt.get("metadata")
    status = REFUND_STATES.get(receipt.get("status")) if isinstance(receipt.get("status"), str) else None
    if (not order or status is None or receipt.get("object") != "refund" or receipt.get("id") != reference
            or not isinstance(details, dict) or details.get("return_case_id") != str(case.id)
            or not order.stripe_payment_id or receipt.get("payment_intent") != order.stripe_payment_id
            or receipt.get("currency") != "cny" or receipt.get("livemode") is not order.payment_live
            or type(receipt.get("amount")) is not int or receipt["amount"] != case.amount_cents):
        abort(409, description="退款回执与当前售后单、支付记录或已审批金额不一致。")
    if case.stripe_refund_id and case.stripe_refund_id != reference and case.status != "refund_failed":
        abort(409, description="该售后单已关联其他退款回执。")
    if case.status == "refunded" and status != "refunded":
        abort(409, description="退款已确认成功，不能退回较早状态。")
    if case.status == "refund_failed" and case.stripe_refund_id == reference and status == "refund_pending":
        abort(409, description="该回执已确认失败，请核对新的退款回执。")
    return status


def apply_return_action(db, conversation, ticket, case, data, receipt=None):
    digest, replayed = replay_return(db, case, data)
    if replayed:
        return return_json(case, internal=g.user.role != "customer")
    if case.version != data.expected_version:
        abort(409, description="售后状态已更新，请刷新后重试。")
    previous, previous_reference = case.status, case.stripe_refund_id
    note, action = None, "ship_return"
    if isinstance(data, CustomerShipment):
        require_return_state(case, {"approved"})
        case.status, case.tracking_no = "return_shipped", data.tracking_no
    else:
        action, note = data.action, data.note
        if action in {"approve_refund", "sync_refund"} and case.service_kind != "return":
            abort(409, description="该售后记录为换货，不能执行退款操作。")
        if action in {"ship_replacement", "complete_exchange"} and case.service_kind != "exchange":
            abort(409, description="该售后记录为退货，不能登记换出商品。")
        if action in {"approve_return", "reject_return"}:
            require_return_state(case, {"requested"})
            case.status = "approved" if action == "approve_return" else "rejected"
        elif action in {"accept_inspection", "reject_inspection"}:
            require_return_state(case, {"return_shipped"})
            case.status = "inspected" if action == "accept_inspection" else "rejected"
        elif action == "approve_refund":
            approve_refund(db, ticket, case, data.amount_cents)
            case.status = "refund_approved"
        elif action == "ship_replacement":
            require_return_state(case, {"inspected"})
            if not data.tracking_no:
                abort(400, description="请填写换出商品的运单号。")
            case.replacement_tracking_no = data.tracking_no
            case.status = "replacement_shipped"
        elif action == "complete_exchange":
            require_return_state(case, {"replacement_shipped"})
            case.status = "exchanged"
        else:
            case.status = verified_refund(ticket, case, data.refund_reference, receipt)
            case.stripe_refund_id = data.refund_reference
    changed = (previous, previous_reference) != (case.status, case.stripe_refund_id)
    now = datetime.now(UTC)
    if changed:
        case.version += 1
        case.updated_at = ticket.updated_at = now
        # Keep the queue's concurrency version and first human response aligned with visible updates.
        ticket.version += 1
        if g.user.role != "customer":
            ticket.first_response_at = ticket.first_response_at or now
        text = f"工单 {ticket.ticket_no} 售后进度：{return_label(case)}。"
        if action == "ship_replacement":
            text += f"换出商品运单号 {case.replacement_tracking_no}。"
        if note:
            text += f"\n{note}"
        append_message(db, conversation, None, "customer" if g.user.role == "customer" else "staff", text,
                       {"blocks": [{"type": "ticket", "ticket_no": ticket.ticket_no, "kind": ticket.kind,
                                    "status": ticket.status}]}, ticket_id=ticket.id, sender_id=g.user.id)
    db.add(ReturnEvent(case_id=case.id, request_id=data.request_id, actor_id=g.user.id, input_hash=digest,
                       status=case.status, details_json={"action": action, "previous": previous, "note": note,
                                                         "refund_reference": case.stripe_refund_id}))
    db.commit()
    return return_json(case, internal=g.user.role != "customer")

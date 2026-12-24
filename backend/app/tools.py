"""Typed agent tool registry. Business modules remain the source of truth."""

from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic, sleep
from typing import Callable, Literal
from uuid import UUID

from flask import Blueprint, request
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from .after_sales import exchange_eligibility, return_eligibility
from .auth import require_roles
from .catalog import recommend_products
from .db import get_db
from .models import Order, Ticket, ToolCall, User
from .tracing import tool_event
from .orders import get_tracking, order_payment_evidence, record_cancellation, serialize_order
from .tickets.service import TicketProposalRejected, open_or_reuse


class ToolError(ValueError):
    def __init__(self, message, status="rejected"):
        super().__init__(message)
        self.status = status


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class OrderQuery(Input):
    order_no: str = Field(pattern=r"^ORD[A-Z0-9]{3,32}$")


class ItemQuery(OrderQuery):
    sku: str | None = Field(default=None, max_length=40)


class SearchProducts(Input):
    category: str | None = Field(default=None, max_length=64)
    term: str | None = Field(default=None, max_length=120)
    max_price_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    attributes: dict[str, str] = Field(default_factory=dict, max_length=12)
    preferred: dict[str, list[str]] = Field(default_factory=dict, max_length=12)
    brand: str | None = Field(default=None, max_length=80)
    limit: int = Field(default=5, ge=1, le=20)


class ProductResult(BaseModel):
    sku: str
    name: str
    category: str
    brand: str | None
    price_cents: int
    in_stock: bool
    matched_preferences: list[str] | None = None


class ShipmentResult(BaseModel):
    carrier: str
    tracking_no: str
    status: str
    last_location: str | None
    last_event_at: str | None
    eta_at: str | None
    delivered_at: str | None
    source: str
    synced_at: str | None
    provider_updated_at: str | None
    provider_mode: str | None
    stale: bool
    timeline: list[dict[str, JsonValue]]


class LogisticsResult(BaseModel):
    order_no: str
    status: str
    shipment: ShipmentResult | None


class OrderResult(BaseModel):
    cancel_refund_status: str | None = None
    revision: str = ""
    order_no: str
    status: str
    placed_at: str | None
    total_cents: int
    paid_cents: int | None
    discount_cents: int | None
    payment_verified_at: str | None
    items: list[dict[str, JsonValue]]


class PaymentResult(BaseModel):
    order_no: str
    paid_cents: int | None
    discount_cents: int | None
    verified_at: str | None


class EligibilityResult(BaseModel):
    decision: Literal["eligible", "ineligible", "manual_review"]
    message: str
    policy: dict[str, JsonValue] | None = None


class PurchaseQuery(Input):
    period: Literal["上周", "本周", "最近30天"]
    category: str | None = Field(max_length=64)
    selected: tuple[str, str] | None = None


class PurchaseResult(BaseModel):
    order_no: str
    sku_snapshot: str
    name_snapshot: str
    category_snapshot: str | None
    unit_price_cents: int


class ComparisonQuery(Input):
    category: str | None = Field(max_length=64)
    purchase: PurchaseResult | None
    higher_price: bool
    budget_cents: int | None = Field(ge=0, le=100_000_000)


class ComparisonResult(BaseModel):
    product: ProductResult
    specs: dict[str, JsonValue]


class TicketWrite(Input):
    kind: Literal["after_sale", "general", "logistics"]
    order_no: str | None = Field(default=None, pattern=r"^ORD[A-Z0-9]{3,32}$")
    item_sku: str | None = Field(default=None, max_length=40)
    service_kind: Literal["return", "exchange"] = "return"
    summary: str = Field(min_length=1, max_length=2000)
    citations: list[dict[str, JsonValue]] = Field(default_factory=list)
    handoff: dict[str, JsonValue] = Field(default_factory=dict)
    recheck_eligibility: bool = False


class TicketResult(BaseModel):
    ticket_id: UUID
    created: bool


class CancelOrder(OrderQuery):
    reason: str | None = Field(default=None, max_length=200)


class CancelResult(BaseModel):
    order_no: str
    status: str
    cancelled: bool
    refund_pending: bool = False


class AddressUpdate(OrderQuery):
    address: str = Field(min_length=8, max_length=200)


class AddressResult(BaseModel):
    order_no: str
    address: str


class RefundRequest(OrderQuery):
    item_sku: str | None = Field(default=None, max_length=40)
    reason: str = Field(min_length=1, max_length=500)


class RefundResult(BaseModel):
    ticket_id: UUID
    ticket_no: str
    created: bool


@dataclass(frozen=True)
class Tool:
    input: type[Input]
    output: object
    handler: Callable | None = None
    risk: str = "low"
    timeout_ms: int = 3000
    retries: int = 1
    confirmation_required: bool = False
    transactional: bool = False
    cost_cents: int = 0
    replay: Callable | None = None


def order_revision(row):
    from hashlib import sha256
    values = (row.id, row.status, row.shipping_address, row.stripe_payment_id, row.paid_cents,
              row.total_cents, row.updated_at, row.cancel_refund_status)
    return sha256(repr(values).encode()).hexdigest()


def query_order(actor, params):
    row = get_db().scalar(select(Order).where(Order.order_no == params.order_no, Order.customer_id == actor))
    return {**serialize_order(row), "revision": order_revision(row)} if row else None


def search_products(_actor, params):
    return recommend_products(**params.model_dump(exclude_none=True))


def purchase_history(actor, params):
    from .conversation_graph.planning import find_purchase

    return find_purchase(actor, params)


def compare_products(_actor, params):
    from .conversation_graph.planning import compare_products as compare

    return compare(params, params.purchase.model_dump() if params.purchase else None)


def lock_owned_order(db, actor, number):
    return db.scalar(select(Order).where(Order.order_no == number, Order.customer_id == actor).with_for_update())


def ticket_handler(db, conversation, turn, params):
    ticket, created = open_or_reuse(db, conversation, turn, params.model_dump())
    if ticket is None:
        raise ToolError("未能核实该订单或商品。", "not_found")
    return TicketResult(ticket_id=ticket.id, created=created)


def replay_ticket(_params, previous):
    return TicketResult(ticket_id=previous.result_id, created=False)


def replay_cancel(params, _previous):
    return CancelResult(order_no=params.order_no, status="cancelled", cancelled=True)


def replay_address(params, _previous):
    return AddressResult(order_no=params.order_no, address=params.address)


def cancel_order(db, conversation, turn, params):
    order = lock_owned_order(db, conversation.customer_id, params.order_no)
    if order is None:
        raise ToolError("未找到该订单。", "not_found")
    if order.status == "cancelled":
        return CancelResult(order_no=order.order_no, status=order.status, cancelled=True,
                            refund_pending=order.cancel_refund_status == "pending")
    if order.status != "processing" or order.shipment is not None:
        raise ToolError("订单已进入发货流程，无法直接取消，请转人工处理。", "rejected")
    record_cancellation(order)
    return CancelResult(order_no=order.order_no, status=order.status, cancelled=True,
                            refund_pending=order.cancel_refund_status == "pending")


def modify_shipping_address(db, conversation, turn, params):
    order = lock_owned_order(db, conversation.customer_id, params.order_no)
    if order is None:
        raise ToolError("未找到该订单。", "not_found")
    if order.status != "processing" or order.shipment is not None:
        raise ToolError("订单已发货或已签收，无法修改收货地址，请转人工处理。", "rejected")
    order.shipping_address = params.address
    return AddressResult(order_no=order.order_no, address=params.address)


def request_refund(db, conversation, turn, params):
    order = lock_owned_order(db, conversation.customer_id, params.order_no)
    if order is None:
        raise ToolError("未找到该订单。", "not_found")
    if order.status == "cancelled":
        raise ToolError("订单已取消，请在我的订单核对退款状态。", "rejected")
    proposal = {"kind": "after_sale", "order_no": params.order_no, "service_kind": "return",
                "item_sku": params.item_sku.upper() if params.item_sku else None,
                "summary": f"退款申请：{params.reason}", "handoff": {"refund_requested": True}}
    ticket, created = open_or_reuse(db, conversation, turn, proposal)
    if ticket is None:
        raise ToolError("请指定要退款的商品，或转人工核对。", "rejected")
    return RefundResult(ticket_id=ticket.id, ticket_no=ticket.ticket_no, created=created)


TOOLS = {
    "search_products": Tool(SearchProducts, list[ProductResult], search_products),
    "compare_products": Tool(ComparisonQuery, list[ComparisonResult], compare_products),
    "query_order": Tool(OrderQuery, OrderResult | None, query_order),
    "query_logistics": Tool(OrderQuery, LogisticsResult | None, lambda actor, p: get_tracking(actor, p.order_no)),
    "query_payment": Tool(OrderQuery, PaymentResult | None, lambda actor, p: order_payment_evidence(actor, p.order_no)),
    "query_purchase_history": Tool(PurchaseQuery, list[PurchaseResult], purchase_history),
    "check_return_eligibility": Tool(ItemQuery, EligibilityResult | None,
                                     lambda actor, p: return_eligibility(actor, p.order_no, p.sku)),
    "check_exchange_eligibility": Tool(ItemQuery, EligibilityResult,
                                       lambda actor, p: exchange_eligibility(actor, p.order_no, p.sku)),
    "create_return_request": Tool(TicketWrite, TicketResult, ticket_handler, risk="medium", retries=0,
                                  confirmation_required=True, transactional=True, replay=replay_ticket),
    "create_support_ticket": Tool(TicketWrite, TicketResult, ticket_handler, risk="low", retries=0,
                                  transactional=True, replay=replay_ticket),
    "cancel_order": Tool(CancelOrder, CancelResult, cancel_order, risk="high", retries=0,
                         confirmation_required=True, transactional=True, replay=replay_cancel),
    "modify_shipping_address": Tool(AddressUpdate, AddressResult, modify_shipping_address, risk="high", retries=0,
                                    confirmation_required=True, transactional=True, replay=replay_address),
    "request_refund": Tool(RefundRequest, RefundResult, request_refund, risk="high", retries=0,
                           confirmation_required=True, transactional=True),
}


class ReadCircuit:
    def __init__(self):
        self.lock = Lock()
        self.failures = {}
        self.open_until = {}
        self.probes = set()

    def enter(self, name):
        with self.lock:
            if name in self.open_until:
                if monotonic() < self.open_until[name] or name in self.probes:
                    raise ToolError("工具暂时不可用，请稍后重试。", "circuit_open")
                self.probes.add(name)

    def finish(self, name, failed):
        with self.lock:
            self.probes.discard(name)
            if not failed:
                self.failures.pop(name, None)
                self.open_until.pop(name, None)
                return
            count = self.failures.get(name, 0) + 1
            self.failures[name] = count
            if count >= 3:
                self.open_until[name] = monotonic() + 30


circuit = ReadCircuit()
admin_tools = Blueprint("admin_tools", __name__, url_prefix="/api/v1/admin/tools")


def validated(spec, actor, payload, db, *, confirmed=False):
    user = db.get(User, actor)
    if not user or not user.is_active or user.role != "customer":
        raise ToolError("无权调用此工具。")
    if spec.handler is None:
        raise ToolError("该工具暂未开放给客服 Agent。")
    if spec.confirmation_required and not confirmed:
        raise ToolError("请先确认本次操作。")
    try:
        return spec.input.model_validate(payload)
    except ValidationError as error:
        raise ToolError("工具参数校验未通过。") from error


def output_of(spec, value):
    try:
        adapter = TypeAdapter(spec.output)
        return adapter.dump_python(adapter.validate_python(value, strict=True), mode="json", exclude_unset=True)
    except ValidationError as error:
        raise ToolError("工具结果未通过校验。", "failed") from error


def statement_timeout(db, milliseconds):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT set_config('statement_timeout', :limit, true)"), {"limit": f"{milliseconds}ms"})


def audit_record(name, actor, turn_id, status, started, attempts, **fields):
    spec = TOOLS[name]
    tool_event(name, round((monotonic() - started) * 1000), status, attempts)
    return ToolCall(tool_name=name, actor_id=actor, turn_id=turn_id, risk=spec.risk,
                    status=status, elapsed_ms=round((monotonic() - started) * 1000),
                    cost_cents=spec.cost_cents, attempts=attempts, **fields)


def read_tool(name, actor, payload, *, turn_id=None, timeout_ms=None, allow_retry=True):
    spec = TOOLS.get(name)
    if spec is None:
        raise ToolError("工具未注册。")
    if spec.handler is None:
        raise ToolError("该工具暂未开放给客服 Agent。")
    if spec.transactional:
        raise ToolError("写工具需要通过业务事务调用。")
    db = get_db()
    started = monotonic()
    budget = min(spec.timeout_ms, timeout_ms if timeout_ms is not None else spec.timeout_ms)
    retries = spec.retries if allow_retry else 0
    attempts, status, entered = 0, "rejected", False
    try:
        params = validated(spec, actor, payload, db)
        circuit.enter(name)
        entered = True
        for attempt in range(retries + 1):
            remaining = budget - int((monotonic() - started) * 1000)
            if remaining <= 0:
                raise ToolError("工具查询已超时。", "timeout")
            attempts += 1
            try:
                with db.begin_nested():
                    statement_timeout(db, remaining)
                    value = output_of(spec, spec.handler(actor, params))
                break
            except OperationalError as error:
                if getattr(error.orig, "sqlstate", None) == "57014":
                    raise ToolError("工具查询已超时。", "timeout") from error
                if attempt == retries:
                    raise ToolError("业务数据暂时无法读取。", "failed") from error
                sleep(min(0.05 * (attempt + 1), 0.2))
        if (monotonic() - started) * 1000 >= budget:
            raise ToolError("工具查询已超时。", "timeout")
        status = "not_found" if value is None else "completed"
        return value
    except ToolError as error:
        status = error.status
        raise
    except SQLAlchemyError as error:
        status = "failed"
        raise ToolError("业务数据暂时无法读取。", status) from error
    finally:
        if entered:
            circuit.finish(name, status in {"timeout", "failed"})
        with Session(db.get_bind()) as audit, audit.begin():
            if audit.get(User, actor) is not None:
                audit.add(audit_record(name, actor, turn_id, status, started, attempts))


def invoke_write_tool(name, db, conversation, turn, payload, *, confirmed=False):
    """Run a transactional tool inside the caller's transaction with audit and idempotency."""
    spec = TOOLS.get(name)
    if spec is None or not spec.transactional or spec.handler is None:
        raise ToolError("该工具不支持业务事务调用。")
    actor = conversation.customer_id
    started = monotonic()
    attempts, entered, final_status = 0, False, "rejected"

    def run(params):
        nonlocal entered
        circuit.enter(name)
        entered = True
        with db.begin_nested():
            statement_timeout(db, spec.timeout_ms)
            value = spec.handler(db, conversation, turn, params)
            output_of(spec, value)
            db.flush()
            if (monotonic() - started) * 1000 >= spec.timeout_ms:
                raise ToolError("工具执行已超时。", "timeout")
        return value

    try:
        if turn.conversation_id != conversation.id:
            raise ToolError("回合与会话不匹配。")
        params = validated(spec, actor, payload, db, confirmed=confirmed)
        fingerprint = sha256(params.model_dump_json().encode()).hexdigest()
        previous = db.scalar(select(ToolCall).where(
            ToolCall.actor_id == actor, ToolCall.tool_name == name, ToolCall.idempotency_key == turn.id))
        if previous is not None:
            if previous.fingerprint != fingerprint:
                raise ToolError("此回合已提交过不同的操作内容。")
            value = spec.replay(params, previous) if spec.replay else run(params)
            output_of(spec, value)
            final_status = "replayed"
            db.add(audit_record(name, actor, turn.id, "replayed", started, 0,
                                result_id=previous.result_id, fingerprint=fingerprint))
            return value
        attempts = 1
        value = run(params)
        final_status = "completed"
        db.add(audit_record(name, actor, turn.id, "completed", started, attempts,
                            result_id=getattr(value, "ticket_id", None),
                            fingerprint=fingerprint, idempotency_key=turn.id))
        return value
    except TicketProposalRejected as error:
        final_status = "rejected"
        db.add(audit_record(name, actor, turn.id, "rejected", started, attempts))
        raise ToolError(str(error)) from error
    except OperationalError as error:
        final_status = "timeout" if getattr(error.orig, "sqlstate", None) == "57014" else "failed"
        db.add(audit_record(name, actor, turn.id, final_status, started, attempts))
        raise ToolError("工具执行暂时不可用，请稍后重试。", final_status) from error
    except ToolError as error:
        final_status = error.status
        db.add(audit_record(name, actor, turn.id, error.status, started, attempts))
        raise
    finally:
        if entered:
            circuit.finish(name, final_status in {"timeout", "failed"})


def write_ticket_tool(db, conversation, turn, payload, *, confirmed=False):
    name = "create_return_request" if payload.get("kind") == "after_sale" else "create_support_ticket"
    value = invoke_write_tool(name, db, conversation, turn, payload, confirmed=confirmed)
    return db.get(Ticket, value.ticket_id), value.created


@admin_tools.get("")
@require_roles("admin")
def tool_registry():
    return {"items": [{
        "name": name, "risk": spec.risk, "enabled": spec.handler is not None,
        "confirmation_required": spec.confirmation_required, "transactional": spec.transactional,
        "timeout_ms": spec.timeout_ms, "retries": spec.retries, "cost_cents": spec.cost_cents,
        "input_schema": spec.input.model_json_schema(), "output_schema": TypeAdapter(spec.output).json_schema(),
    } for name, spec in TOOLS.items()]}


@admin_tools.get("/audit")
@require_roles("admin")
def tool_audit():
    limit = min(100, max(1, request.args.get("limit", 30, type=int)))
    rows = get_db().scalars(select(ToolCall).order_by(ToolCall.created_at.desc(), ToolCall.id.desc()).limit(limit))
    return {"items": [{"tool": row.tool_name, "risk": row.risk, "status": row.status,
                       "elapsed_ms": row.elapsed_ms, "cost_cents": row.cost_cents, "attempts": row.attempts,
                       "turn_id": str(row.turn_id) if row.turn_id else None, "created_at": row.created_at}
                      for row in rows]}


def summarize(rows):
    elapsed = sorted(row.elapsed_ms for row in rows)
    total = len(elapsed)
    if not total:
        return {"calls": 0, "completed": 0, "replayed": 0, "rejected": 0, "not_found": 0,
                "timeout": 0, "failed": 0, "circuit_open": 0, "success_rate": 0,
                "avg_elapsed_ms": 0, "p95_elapsed_ms": 0, "cost_cents": 0}
    success = sum(row.status in {"completed", "replayed"} for row in rows)
    return {
        "calls": total,
        "completed": sum(row.status == "completed" for row in rows),
        "replayed": sum(row.status == "replayed" for row in rows),
        "rejected": sum(row.status == "rejected" for row in rows),
        "not_found": sum(row.status == "not_found" for row in rows),
        "timeout": sum(row.status == "timeout" for row in rows),
        "failed": sum(row.status == "failed" for row in rows),
        "circuit_open": sum(row.status == "circuit_open" for row in rows),
        "success_rate": round(success / total, 4),
        "avg_elapsed_ms": round(sum(elapsed) / total),
        "p95_elapsed_ms": elapsed[min(total - 1, max(0, round(0.95 * (total - 1))))],
        "cost_cents": sum(row.cost_cents for row in rows),
    }


@admin_tools.get("/metrics")
@require_roles("admin")
def tool_metrics():
    window = min(2000, max(1, request.args.get("window", 500, type=int)))
    rows = list(get_db().scalars(select(ToolCall).order_by(ToolCall.created_at.desc(), ToolCall.id.desc()).limit(window)))
    names = sorted({row.tool_name for row in rows})
    return {"window": len(rows), "total": summarize(rows), "items": [
        {"tool": name, "risk": TOOLS[name].risk if name in TOOLS else "unknown",
         **summarize([row for row in rows if row.tool_name == name])}
        for name in names]}

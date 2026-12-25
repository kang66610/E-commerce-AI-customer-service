from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
import logging
from time import monotonic
from typing import Annotated, Callable, TypedDict
from operator import add
from langgraph.types import Send
from uuid import UUID

from flask import Flask
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from ..catalog import available_categories
from ..db import get_db
from ..knowledge import retrieve_faq
from ..rag import retrieve_knowledge
from ..privacy import redact
from ..tracing import measured, span
from .supervisor import authorize, expert, prioritize, supervisor, verify
from ..models import Conversation, ImageAttachment, Order, OrderItem, ReturnCase, Ticket
from ..orders import cancellation_message, owned_order_id, owned_order_items, owned_order_number
from ..returns import return_label
from ..tickets.service import KIND_NAMES, STATUS_NAMES, conversation_tickets, ticket_block
from ..tools import ToolError, read_tool
from ..vision import VisionUnavailable, classify_image
from .router import ACTION_CONFIRMATIONS, ORDER, TOPIC_TERMS, CLAUSE_BOUNDARY, contains, resolve_route
from .planning import CONFIRMATIONS, MAX_CANDIDATES, planner, run_plan


LOGGER = logging.getLogger(__name__)
ORDER_LABELS = {"processing": "待发货", "shipped": "已发货", "delivered": "已送达", "cancelled": "已取消"}
SHIPMENT_LABELS = {"pending": "待揽收", "in_transit": "运输中", "delivered": "已送达", "exception": "物流异常"}
DEFERRED_LABELS = {"smalltalk": "问候", "action": "订单操作", "order": "订单相关问题", "exchange": "换货申请",
                   "ticket": "工单查询", "handoff": "人工咨询", "image": "商品图片", "product": "商品推荐",
                   "faq": "店铺政策"}
NODE_LABELS = {"smalltalk": "问候与寒暄", "action": "订单操作", "order": "订单 / 物流查询",
               "exchange": "核对换货商品", "ticket": "工单查询", "handoff": "人工工单", "image": "图片识别",
               "product": "商品推荐", "faq": "政策知识库", "planning": "动态任务规划"}
SMALLTALK_REPLIES = {
    "greeting": "你好，我是千姬客服。可以帮你查订单物流、核对退换货、推荐商品或转人工，直接说想处理什么就行。",
    "thanks": "不客气，还有其他问题随时告诉我。",
    "bye": "好的，有需要随时回来找我。",
}


@dataclass(frozen=True)
class ActorContext:
    application: Flask
    customer_id: UUID
    planning_progress: Callable[[dict], None] | None = None


class ChatState(TypedDict, total=False):
    text: str
    turn_id: str
    recent_messages: list[dict]
    preference_revision: int | None
    conversation_id: str
    attachment_id: str | None
    context: dict
    route: dict
    remaining: list[str]
    priority: list[str]
    cycle: int
    started: float
    batch: list[str]
    shared: dict
    reports: Annotated[list[dict], add]
    accepted: dict
    retried: list[str]
    deferred: list[str]
    results: list[dict]
    answer: str
    payload: dict
    ticket_proposal: dict | None
    action_proposal: dict | None
    planning_goal: dict
    trace: dict


def result(status, text="", blocks=None, evidence=None, pending=None, context_patch=None, proposal=None,
           action_proposal=None, trace_patch=None):
    return {"status": status, "data": {"text": text, "blocks": blocks or []}, "evidence_refs": evidence or [],
            "pending": pending, "context_patch": context_patch or {}, "proposal": proposal,
            "action_proposal": action_proposal, "trace_patch": trace_patch or {}}


def run_tool(state, customer_id, name, **payload):
    authorize(name)
    turn_id = UUID(state["turn_id"]) if state.get("turn_id") else None
    return read_tool(name, customer_id, payload, turn_id=turn_id)


def order_agent(state, customer_id):
    route = state["route"]
    orders = route["orders"]
    texts, blocks, citations, verified = [], [], [], []
    pending = None
    proposal = None
    check = route["return_check"]
    payment = route.get("payment", False)
    request_return = route["return_request"]
    scoped = route.get("scoped_reads", {})
    if not orders or (check and len(orders) > 1 and not scoped):
        pending = {"kind": "order_lookup", "missing_fields": ["order_no"],
                   "tracking": route["tracking"] and not orders, "return_check": check, "payment": payment and not orders,
                   "return_request": request_return, "return_summary": route["return_summary"]}
    reads = []
    if route.get("lookup_category"):
        reads.append("query_order")
    if route["tracking"]:
        reads.append("query_logistics")
    if check and (len(orders) == 1 or scoped):
        reads.append("check_return_eligibility")
    if payment:
        reads.append("query_payment")
    if orders and not scoped:
        reads = prioritize(state["text"], reads, str)
    for number in orders:
        sku = route.get("return_item_sku")
        facts = {}
        for tool in reads:
            if scoped and tool not in scoped[number]:
                continue
            params = {"sku": sku} if tool == "check_return_eligibility" else {}
            facts[tool] = run_tool(state, customer_id, tool, order_no=number, **params)
        tracking = facts.get("query_logistics")
        eligibility = facts.get("check_return_eligibility")
        receipt = facts.get("query_payment")
        if route.get("lookup_category"):
            if facts.get("query_order"):
                verified.append(number)
            else:
                texts.append(f"没有查到订单 {number}，请核对订单号及下单账户。")
            continue
        if tracking is None and eligibility is None and receipt is None and facts:
            texts.append(f"没有查到订单 {number}，请核对订单号及下单账户。")
            continue
        order_id = None
        if tracking is not None or eligibility is not None or receipt is not None:
            verified.append(number)
            order_id = owned_order_id(customer_id, number)
        if tracking is not None:
            shipment = tracking["shipment"]
            if shipment is None:
                texts.append(f"{number} {ORDER_LABELS[tracking['status']]}，暂无物流轨迹。")
            else:
                texts.append(f"{number} 的包裹状态为{SHIPMENT_LABELS[shipment['status']]}。")
                if shipment["stale"]:
                    texts.append("物流超过 24 小时未同步，当前展示的是最近一次已核实记录。")
                blocks.append({"type": "tracking", "order_no": number, **{
                    key: shipment[key] for key in ("carrier", "tracking_no", "status", "last_location", "last_event_at",
                                                   "eta_at", "source", "synced_at", "provider_updated_at", "stale", "provider_mode")}})
        if receipt is not None:
            if receipt["verified_at"] and receipt["paid_cents"] is not None and receipt["discount_cents"] is not None:
                texts.append(f"{number} 实际优惠 ¥{receipt['discount_cents'] / 100:.2f}，实付 ¥{receipt['paid_cents'] / 100:.2f}。"
                             f"依据是订单关联的支付记录，核实时点 {receipt['verified_at']}。")
            else:
                texts.append(f"{number} 暂无已核实的支付明细，无法确认这笔订单的实际优惠或实付金额。")
        if eligibility is not None:
            texts.append(f"{number} 的退货资格：{eligibility['message']}")
            if eligibility["policy"]:
                citations.append(eligibility["policy"])
            if request_return and eligibility["decision"] in {"eligible", "manual_review"}:
                items = owned_order_items(customer_id, order_id)
                selected = next((item for item in items if item.sku_snapshot.upper() == sku), None) if sku else (
                    items[0] if len(items) == 1 else None)
                summary = route["return_summary"] or state["text"]
                if selected is not None:
                    proposal = {"kind": "after_sale", "order_no": number, "item_sku": selected.sku_snapshot,
                                "summary": summary, "citations": citations,
                                "handoff": {"return_check": eligibility["message"]}}
                elif items:
                    choices = "、".join(f"{item.name_snapshot}（{item.sku_snapshot}）" for item in items)
                    texts.append(f"请确认要退哪件商品，回复对应 SKU 即可：{choices}。")
                    pending = {"kind": "return_item", "order_no": number, "return_summary": summary,
                               "choices": [item.sku_snapshot.upper() for item in items]}
                else:
                    texts.append("这笔订单暂时查不到商品明细，可以转人工核对。")
            elif request_return and not route["handoff"]:
                texts.append("如需人工核对，可以回复「转人工」。")
            elif route["conditional_return"] and eligibility["decision"] in {"eligible", "manual_review"}:
                pending = {"kind": "return_request", "confirm": True,
                           "order_id": str(order_id) if order_id else None, "order_no": number,
                           "return_summary": state["text"]}
    context_patch = {}
    if orders:
        active_id = owned_order_id(customer_id, verified[0]) if len(orders) == len(verified) == 1 else None
        context_patch["active_order_id"] = str(active_id) if active_id else None
        context_patch["reads_by_order"] = {n: reads for n, reads in scoped.items() if n in verified}
        context_patch["order_reads"] = [intent for intent in route["intents"]
                                        if intent in {"order_tracking", "return_policy", "order_payment"}]
        # Preserve the displayed order, including gaps. Never shift a later order into a missing slot.
        if len(orders) > 1:
            context_patch["order_choices"] = [n if n in verified else None for n in orders]
        elif not route.get("ordinal_order"):
            context_patch["order_choices"] = verified
    status = "OK" if verified else ("NOT_FOUND" if orders and texts else "EMPTY")
    answer = result(status, "\n".join(texts), blocks, citations, pending, context_patch, proposal)
    if route.get("same_category") and context_patch.get("active_order_id"):
        with span("delegate.order.category"):
            items = owned_order_items(customer_id, UUID(context_patch["active_order_id"]))
            categories = {item.category_snapshot for item in items}
            if len(categories) == 1 and None not in categories:
                answer["category_hint"] = categories.pop()
    return answer


def smalltalk_agent(state, _customer_id):
    return result("OK", SMALLTALK_REPLIES.get(state["route"]["smalltalk"], SMALLTALK_REPLIES["greeting"]))


def action_agent(state, customer_id):
    request = state["route"]["action"]
    if request.get("expired"):
        return result("EMPTY", "当前没有可用的确认请求，之前的确认已失效。本次没有执行任何操作。如需办理，请重新说明订单号和要办理的事项。")
    kind = request["kind"]
    number = request.get("order_no")
    if not number:
        return result("EMPTY", "请提供要处理的订单号，例如 ORD002。",
                      pending={"kind": "action_order", "action": kind, "summary": state["text"][:500]})
    order = run_tool(state, customer_id, "query_order", order_no=number)
    if order is None:
        return result("NOT_FOUND", f"没有查到订单 {number}，请核对订单号及下单账户。")
    label = ORDER_LABELS[order["status"]]
    if kind == "cancel_order":
        if order["status"] != "processing":
            return result("NOT_ELIGIBLE", f"{number} 当前{label}，无法直接取消。可以回复「转人工」由客服协助。")
        if request.get("confirmed"):
            return result("OK", f"正在取消订单 {number}。", action_proposal={
                "tool": "cancel_order", "params": {"order_no": number}})
        return result("OK", f"订单 {number} 当前{label}，确认取消后不可恢复。请回复「{ACTION_CONFIRMATIONS[kind]}」。",
                      pending={"kind": "action_confirm", "action": kind, "revision": order["revision"], "params": {"order_no": number},
                               "expected": ACTION_CONFIRMATIONS[kind], "order_no": number})
    if kind == "modify_shipping_address":
        if order["status"] != "processing":
            return result("NOT_ELIGIBLE", f"{number} 当前{label}，无法修改收货地址。可以回复「转人工」由客服协助。")
        address = (request.get("address") or "").strip()
        if not address:
            return result("EMPTY", "请直接发送新的收货地址，包含省市区和详细地址。",
                          pending={"kind": "action_address", "action": kind, "order_no": number})
        if request.get("confirmed"):
            return result("OK", f"正在更新订单 {number} 的收货地址。", action_proposal={
                "tool": "modify_shipping_address", "params": {"order_no": number, "address": address}})
        return result("OK", f"确认将订单 {number} 的收货地址改为「{address}」？"
                            f"请回复「{ACTION_CONFIRMATIONS[kind]}」。",
                      pending={"kind": "action_confirm", "action": kind, "revision": order["revision"],
                               "params": {"order_no": number, "address": address},
                               "expected": ACTION_CONFIRMATIONS[kind], "order_no": number})
    if order["status"] == "cancelled":
        return result("NOT_ELIGIBLE", f"{number} " + cancellation_message(order.get("cancel_refund_status")))
    items = order.get("items") or []
    sku = (request.get("item_sku") or "").upper() or None
    if not sku and len(items) == 1:
        sku = items[0]["sku"].upper()
    if not sku:
        if items:
            choices = "、".join(f"{item['name']}（{item['sku']}）" for item in items)
            return result("EMPTY", f"{number} 有多件商品，请回复要申请退款的 SKU：{choices}。",
                          pending={"kind": "action_item", "action": kind, "order_no": number,
                                   "choices": [item["sku"].upper() for item in items],
                                   "summary": request.get("summary") or state["text"][:500]})
        return result("NOT_ELIGIBLE", f"{number} 暂时查不到商品明细，可以回复「转人工」协助处理。")
    if sku not in {item["sku"].upper() for item in items}:
        return result("EMPTY", f"{number} 中没有 SKU {sku}，请重新确认要退款的商品。")
    name = next(item["name"] for item in items if item["sku"].upper() == sku)
    reason = (request.get("reason") or "顾客申请退款")[:500]
    if request.get("confirmed"):
        return result("OK", f"正在为 {number} 的 {name} 提交退款申请。", action_proposal={
            "tool": "request_refund", "params": {"order_no": number, "item_sku": sku, "reason": reason}})
    return result("OK", f"确认对 {number} 的 {name}（{sku}）发起退款申请？"
                        f"请回复「{ACTION_CONFIRMATIONS[kind]}」。",
                  pending={"kind": "action_confirm", "action": kind, "revision": order["revision"],
                           "params": {"order_no": number, "item_sku": sku, "reason": reason},
                           "expected": ACTION_CONFIRMATIONS[kind], "order_no": number})


def handoff_agent(state, customer_id):
    if any(item["proposal"] for item in state["results"]):
        return result("EMPTY")
    route = state["route"]
    order_numbers = route["orders"]
    number = order_numbers[0] if len(order_numbers) == 1 else None
    known = next((row for row in state.get("shared", {}).get("tracking", []) if row["order_no"] == number), None)
    if known:
        with span("delegate.order.handoff"):
            tracking = {"shipment": known}
    else:
        tracking = run_tool(state, customer_id, "query_logistics", order_no=number) if number else None
    kind = "logistics" if route["tracking"] else "general"
    shipment = tracking["shipment"] if tracking else None
    handoff = {"tracking_status": SHIPMENT_LABELS[shipment["status"]], "tracking_updated_at": shipment["last_event_at"]} if shipment else {}
    return result("OK", proposal={"kind": kind, "order_no": number if tracking else None,
                                  "summary": state["text"], "handoff": handoff})


def exchange_agent(state, customer_id):
    request = state["route"]["exchange"]
    number, sku = request["order_no"], request["sku"]
    order = run_tool(state, customer_id, "query_order", order_no=number) if number else None
    if order and order["status"] != "delivered":
        return result("NOT_ELIGIBLE", f"{number} 尚未记录签收，暂时无法提交换货，请核对对应订单。",
                      context_patch={"exchange_pending": None})
    if order and sku:
        order_id = owned_order_id(customer_id, number)
        items = owned_order_items(customer_id, order_id)
        selected = next((item for item in items if item.sku_snapshot.upper() == sku), None)
        if selected is not None:
            return result("OK", context_patch={"exchange_pending": None}, proposal={
                "kind": "after_sale", "service_kind": "exchange", "order_no": number, "item_sku": selected.sku_snapshot,
                "summary": request["summary"],
                "handoff": {"return_check": f"已核对签收订单及商品 {selected.name_snapshot}（{selected.sku_snapshot}），等待人工审核换货。"},
            })
    candidates = (select(Order.order_no, OrderItem.name_snapshot, OrderItem.sku_snapshot).join(OrderItem)
                  .where(Order.customer_id == customer_id, Order.status == "delivered"))
    if order:
        candidates = candidates.where(Order.order_no == number)
    elif request["category"]:
        candidates = candidates.where(OrderItem.category_snapshot == request["category"])
    rows = get_db().execute(candidates.order_by(Order.placed_at.desc(), Order.order_no, OrderItem.sku_snapshot).limit(5))
    choices = "、".join(f"{row.order_no} {row.name_snapshot}（{row.sku_snapshot}）" for row in rows)
    prefix = ""
    if number and not order:
        prefix = "未找到该换货订单，请核对单号及下单账户。"
    elif number and sku:
        prefix = "该换货订单中没有匹配的 SKU。"
    prompt = f"{prefix}请提供换货商品的订单号和 SKU。"
    if choices:
        prompt += f"可选商品：{choices}。"
    return result("EMPTY", prompt, context_patch={"exchange_pending": {
        "order_no": number if order else None, "sku": sku if not number else None, "category": request["category"],
        "summary": request["summary"], "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
    }})


def ticket_agent(state, customer_id):
    route = state["route"]
    numbers = route.get("ticket_numbers") or []
    db = get_db()
    eager = (selectinload(Ticket.assignee), selectinload(Ticket.return_case), selectinload(Ticket.order_item))
    if numbers:
        rows = list(db.scalars(select(Ticket).options(*eager).where(
            Ticket.customer_id == customer_id, Ticket.ticket_no.in_(numbers))))
        found = {row.ticket_no: row for row in rows}
        texts = [f"没有查到工单 {number}，请核对工单号。" for number in numbers if number not in found]
        texts.extend(ticket_text(row) for row in rows)
        return result("OK" if rows else "NOT_FOUND", "\n".join(texts),
                      blocks=[ticket_block(row) for row in rows] if len(rows) == 1 else [])
    query = conversation_tickets(UUID(state["conversation_id"]), customer_id)
    if route.get("after_sale_status"):
        query = select(Ticket).join(ReturnCase, ReturnCase.ticket_id == Ticket.id).where(Ticket.customer_id == customer_id)
        if route.get("exchange_status"):
            query = query.where(ReturnCase.service_kind == "exchange")
    if route["orders"]:
        if route.get("after_sale_status"):
            query = query.join(Order).where(Order.order_no.in_(route["orders"]))
        else:
            query = select(Ticket).join(Order).where(Ticket.customer_id == customer_id, Order.order_no.in_(route["orders"]))
    rows = list(db.scalars(query.options(*eager).order_by(Ticket.created_at.desc()).limit(3)))
    if not rows:
        if route.get("resume_exchange"):
            return result("EMPTY", "还没有登记换货工单。请提供换货商品的订单号和 SKU。", context_patch={
                "exchange_pending": {"summary": state["text"],
                                     "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat()},
            })
        return result("EMPTY", "没有找到可查询的售后记录。" if route.get("after_sale_status") else "这个会话还没有工单记录。")
    if len(rows) > 1:
        listing = "、".join(f"{row.ticket_no}（{row.order_item.sku_snapshot + '·' if row.order_item else ''}"
                           f"{return_label(row.return_case) if row.return_case else STATUS_NAMES[row.status]}）" for row in rows)
        return result("OK", f"有多张工单：{listing}。请回复要查询的工单号。")
    return result("OK", ticket_text(rows[0]), [ticket_block(rows[0])])


def ticket_text(ticket):
    parts = [f"工单 {ticket.ticket_no}（{KIND_NAMES[ticket.kind]}）当前状态：{STATUS_NAMES[ticket.status]}。"]
    if ticket.assignee is not None:
        parts.append(f"受理人：{ticket.assignee.display_name}。")
    if ticket.resolution:
        parts.append(f"处理结果：{ticket.resolution}")
    if ticket.return_case:
        parts.append(f"商品售后：{return_label(ticket.return_case)}。")
        if ticket.return_case.replacement_tracking_no:
            parts.append(f"换出商品运单号：{ticket.return_case.replacement_tracking_no}。")
        if ticket.return_case.status == "refunded":
            source = "支付平台确认原路退款" if ticket.return_case.stripe_refund_id else "售后记录中的退款金额为"
            parts.append(f"{source} ¥{ticket.return_case.amount_cents / 100:.2f}。")
    parts.append(f"最近更新：{readable_time(ticket.updated_at)}。")
    return "".join(parts)


def readable_time(value):
    return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def product_agent(state, customer_id):
    from ..preferences import active_preferences

    route = state["route"]
    if visual := state.get("shared", {}).get("visual"):
        return visual_candidates(state, customer_id, **visual)
    if route.get("product_ref") == "":
        filters = state.get("context", {}).get("product_filters") or {}
        if filters and not filters.get("choices") and not filters.get("reference_price_cents"):
            return result("EMPTY", "上次筛选没有找到可售商品。可以放宽预算或颜色要求，也可以直接发商品编号。",
                          context_patch={"product_filters": filters})
        return result("EMPTY", "请告诉我具体是哪一款，例如推荐列表中的第几款，或直接发商品编号。")
    filters = route["product_filters"]
    if route.get("same_category"):
        category = state.get("shared", {}).get("category")
        if not category:
            return result("EMPTY", "还不能确定要对比的商品，请告诉我具体品类。",
                          pending={"kind": "product_search", "missing_fields": ["product_category"],
                                   "max_price_cents": filters["max_price_cents"]})
        filters = {**filters, "category": category}
    budget = filters["max_price_cents"]
    if route["need_category"] and not filters["category"]:
        return result("EMPTY", pending={"kind": "product_search", "missing_fields": ["product_category"],
                                        "max_price_cents": budget})
    category = filters["category"]
    term = filters["terms"][0] if filters["terms"] else None
    attributes = filters["attributes"]
    context = {"category": category, "terms": filters["terms"], "attributes": attributes,
               "max_price_cents": budget}
    message = state["text"]
    memory = (active_preferences(customer_id, category) if state.get("preference_revision") is not None and category and not term
              and not contains(message, ("不按偏好", "忽略偏好", "不要记忆", "不喜欢", "送朋友", "送人", "替别人")) else {})
    applied = []
    if budget is None and "budget_cents" in memory and not contains(message, ("预算不限", "不限预算", "价格不限", "不限价格", "贵一点", "贵一些")):
        budget = memory["budget_cents"]
        applied.append(f"预算约 {budget / 100:g} 元")
    preferred = {}
    if memory.get("usage") == "运动" and not contains(message, ("通勤", "办公", "游戏", "不运动")):
        applied.append("运动用途")
        preferred.update({"用途": ("运动",), "防汗": ("支持", "是"), "防水": ("IPX4", "IPX5", "IPX6", "IPX7", "IPX8")})
    if memory.get("fit") == "轻便" and not contains(message, ("不考虑重量", "重量不限")):
        applied.append("轻便佩戴")
        preferred["佩戴"] = ("轻便", "轻量")
    if memory.get("size") and not contains(message, ("尺码", "尺寸", "表盘")):
        applied.append(f"尺码或规格 {memory['size']}")
        preferred.update({"尺码": (memory["size"],), "表盘": (memory["size"],)})
    rows = run_tool(state, customer_id, "search_products", category=category, term=term, max_price_cents=budget,
                    attributes=attributes, preferred={key: list(options) for key, options in preferred.items()})
    if route.get("product_ref"):
        rows = [row for row in rows if row["sku"] == term]
        if not rows:
            return result("EMPTY", f"{term} 当前没有可售库存，请重新选择商品。")
        context = {**state["context"]["product_filters"], "selected": term}
    introduction = f"参考你之前保存的偏好：{'、'.join(applied)}。" if applied else ""
    if not rows:
        return {**result("EMPTY", introduction + "目前没有找到符合这些条件的在售商品。可以告诉我愿意放宽的价格或规格。",
                         context_patch={"product_filters": context}), "personalization_used": bool(applied)}
    if not preferred and not contains(message, ("最便宜", "最低价", "从低到高")):
        rows = prioritize(message, rows, lambda row: {k: row[k] for k in ("name", "category", "price_cents")})
    if not route.get("product_ref"):
        context["choices"] = [row["sku"] for row in rows]
    context["reference_price_cents"] = rows[0]["price_cents"]
    blocks = [{"type": "product", "currency": "CNY", **row} for row in rows]
    label = "找到以下符合条件的在售商品。" if category or term or budget is not None else "当前可查看以下在售商品。"
    if route.get("product_ref"):
        label = f"{rows[0]['name']}（{term}）售价 ¥{rows[0]['price_cents'] / 100:.2f}，当前有库存。"
    matched = {key for row in rows for key in row.get("matched_preferences", [])}
    if preferred:
        if matched:
            label = f"已按目录标注的{'、'.join(sorted(matched))}优先排序。未标注的规格待核实。"
        else:
            label = "当前商品目录缺少这些规格的标注。以下商品符合其余筛选条件。"
    return {**result("OK", introduction + label, blocks, context_patch={"product_filters": context}),
            "personalization_used": bool(applied)}


def image_evidence(state, actor):
    route = state["route"]
    with actor.application.app_context():
        content = get_db().scalar(select(ImageAttachment.content).join(Conversation).where(
            ImageAttachment.id == UUID(state["attachment_id"]), Conversation.id == UUID(state["conversation_id"]),
            Conversation.customer_id == actor.customer_id))
        categories = available_categories()
    if content is None:
        return result("NOT_FOUND", "这张图片无法读取，请重新上传。")
    try:
        authorize("classify_image")
        observed = classify_image(content, categories, actor.application.config)
    except VisionUnavailable:
        observed = None
    identified = observed.category if observed and observed.category in categories else None
    category = route["category"] or identified
    if not category:
        if observed and observed.alternatives:
            return result("NO_EVIDENCE", f"图片可能对应{'或'.join(observed.alternatives)}。请确认品类，或补拍商品正面和标识。")
        if observed:
            return result("NO_EVIDENCE", "暂时无法从图片确认店里对应的商品。请补拍商品正面或标识，也可以补充名称和型号。")
        return result("UNAVAILABLE", "图片识别暂时不可用。你可以补充商品名称、品类或型号继续查询。")

    budget = route["max_price_cents"]
    feature = observed.feature if observed and identified == category else None
    brand = observed.brand if observed and identified == category else None
    return {**result("OK"), "delegate": dict(category=category, identified=identified, brand=brand,
                                             feature=feature, budget=budget)}


def visual_candidates(state, customer_id, category, identified, brand, feature, budget):
    preferred = run_tool(state, customer_id, "search_products", category=category, term=feature,
                         max_price_cents=budget, brand=brand, limit=3) if brand or feature else []
    candidates = run_tool(state, customer_id, "search_products", category=category, max_price_cents=budget, limit=3)
    rows = list({row["sku"]: row for row in preferred + candidates}.values())[:3]
    if not rows:
        return result("EMPTY", f"暂未找到符合条件的在售{category}。可以补充型号或调整预算。")
    basis = f"照片看起来像{category}。" if category == identified else f"按你填写的品类「{category}」查找。"
    return result("OK", f"{basis}以下是店内的同类候选，可再核对品牌、型号和规格。",
                  blocks=[{"type": "product", "currency": "CNY", **row} for row in rows],
                  context_patch={"product_filters": {"category": category, "terms": [], "max_price_cents": budget,
                                                    "reference_price_cents": rows[0]["price_cents"]}})


@measured("image")
def image_agent(state, runtime: Runtime[ActorContext]):
    started = monotonic()
    try:
        evidence = image_evidence(state, runtime.context)
    except (SQLAlchemyError, ToolError) as error:
        LOGGER.warning("Image matching read failed (%s)", type(error).__name__)
        evidence = result("UNAVAILABLE", "暂时无法读取图片或商品信息，请稍后再试。")
    trace = dict(state.get("trace") or {})
    trace["nodes"] = [*trace.get("nodes", []), {
        "node": "image", "label": NODE_LABELS["image"], "status": evidence["status"],
        "elapsed_ms": round((monotonic() - started) * 1000)}]
    return {"remaining": state["remaining"][1:], "results": [*state["results"], evidence], "trace": trace}


def faq_agent(state, customer_id):
    content = state["text"]
    route = state["route"]
    category = route["category"] or ""
    topics = route["faq_topics"]
    # Do not substitute today's policy for an unresolved order-specific check.
    if route.get("specific_return") and not route.get("general_return"):
        topics = [topic for topic in topics if topic != "return"]
        if not topics:
            return result("EMPTY")
    if route.get("policy_query"):
        content = route["policy_query"]
    elif len(route.get("intents", [])) > 1 or len(topics) > 1:
        clauses = [c for c in CLAUSE_BOUNDARY.split(content) if c.strip()]
        queries = {}
        for topic in topics:
            relevant = [c for c in clauses if contains(c, TOPIC_TERMS.get(topic, ()))]
            if relevant:
                queries[topic] = "，".join(relevant)
        if route.get("payment") and "promotion" in topics and contains(content, ("会员优惠", "会员活动", "当前优惠", "现在的优惠")):
            queries["promotion"] = "当前会员有哪些优惠和满减活动？"
        if route.get("general_return") and "return" in topics:
            fees = [c for c in clauses if contains(c, ("运费", "邮费", "快递费"))]
            if fees:
                if contains(fees[0], ("退货", "寄回", "售后", "退回")):
                    queries["return"] = "，".join(fees)
                else:
                    queries["return"] = "退货运费由谁承担？" if contains(fees[0], ("谁出", "谁付", "谁承担")) else "退货" + fees[0]
        if len(queries) > 1:
            parts = [faq_agent({**state, "text": query, "route": {
                **route, "faq_topics": [topic], "policy_query": query}}, customer_id)
                for topic, query in queries.items()]
            return result("OK" if any(p["evidence_refs"] for p in parts) else "NO_EVIDENCE",
                          "\n\n".join(dict.fromkeys(p["data"]["text"] for p in parts)),
                          evidence=[ref for p in parts for ref in p["evidence_refs"]],
                          trace_patch={"retrieval": parts[0]["trace_patch"]["retrieval"],
                                       "retrievals": [p["trace_patch"]["retrieval"] for p in parts]})
        if len(queries) == 1:
            content = next(iter(queries.values()))
    turn_id = UUID(state["turn_id"]) if state.get("turn_id") else None
    authorize("retrieve_knowledge")
    try:
        found, meta = retrieve_knowledge(content, topics, category, state.get("recent_messages"), turn_id)
    except Exception as error:  # noqa: BLE001 - retrieval must not break the turn
        LOGGER.warning("RAG retrieval unavailable (%s); falling back to lexical", type(error).__name__)
        if isinstance(error, SQLAlchemyError):
            get_db().rollback()
        found = retrieve_faq(content, topics, category)
        meta = {"mode": "lexical", "hit": bool(found), "decision": "answered" if found else "no_evidence",
                "timings": {}, "filters": {"topics": topics, "category": category}}
    trace = {"retrieval": {"mode": meta.get("mode"), "hit": meta.get("hit"),
                           "decision": meta.get("decision"), "rewritten_query": meta.get("rewritten_query"),
                           "timings": meta.get("timings"), "filters": meta.get("filters")}}
    if not found:
        return result("NO_EVIDENCE", "暂未找到相关的店铺政策，可以换个说法，或回复「转人工」由客服确认。" if topics
                      else "可以问我商品、订单物流或店铺政策，例如「推荐一款手表」。", trace_patch=trace)
    found = prioritize(content, found, lambda row: row["title"])
    excerpts = [row["body"] if len(row["body"]) <= 900 else row["body"][:900] + "…" for row in found]
    texts = [f"{row['title']}（v{row['version_no']}）\n{excerpt}" for row, excerpt in zip(found, excerpts)]
    citations = [{key: value for key, value in row.items()
                  if key not in {"body", "heading", "score", "scores", "topic"}} for row in found]
    return result("OK", "\n\n".join(texts), evidence=[{**citation, "excerpt": excerpt}
                                                        for citation, excerpt in zip(citations, excerpts)],
                  context_patch={"policy_focus": {"topic": found[0].get("topic") or (topics or ["general"])[0],
                                                   "title": found[0]["title"]}} if len(found) == 1 else {},
                  trace_patch=trace)


def tool_node(agent, unavailable):
    @measured(agent.__name__.removesuffix("_agent"))
    def run(state: ChatState, runtime: Runtime[ActorContext]):
        started = monotonic()
        try:
            with runtime.context.application.app_context():
                evidence = agent(state, runtime.context.customer_id)
        except (SQLAlchemyError, ToolError) as error:
            LOGGER.warning("Text support read failed in %s (%s)", agent.__name__, type(error).__name__)
            evidence = result("UNAVAILABLE", unavailable)
            evidence["rejected"] = isinstance(error, ToolError) and error.status == "rejected"
        name = agent.__name__.removesuffix("_agent")
        trace = dict(state.get("trace") or {})
        trace.update(evidence.get("trace_patch") or {})
        trace["nodes"] = [*trace.get("nodes", []), {
            "node": name, "label": NODE_LABELS.get(name, name), "status": evidence["status"],
            "elapsed_ms": round((monotonic() - started) * 1000)}]
        return {"remaining": state["remaining"][1:], "results": [*state["results"], evidence], "trace": trace}

    return run


@measured("planning")
def planning_node(state: ChatState, runtime: Runtime[ActorContext]):
    from .planning import Goal

    started = monotonic()
    raw = state["planning_goal"]
    trace = dict(state["trace"])
    context = {"planning_pending": None}
    output = []
    if raw.get("kind") == "confirm":
        trace["planning"]["plan_steps"] = [{"key": "submit_after_sale", "status": "running",
                                            "detail": "已收到确认，正在复核资格。"}]
        output.append(result("OK", proposal={
            "kind": "after_sale", "service_kind": raw["service_kind"], "order_no": raw["order_no"],
            "item_sku": raw["sku"], "summary": raw["summary"], "citations": raw["citations"],
            "recheck_eligibility": True,
        }, context_patch=context))
    elif raw.get("kind") == "mismatch":
        trace["planning"]["plan_steps"] = [{"key": "confirmation", "status": "blocked",
                                            "detail": f"确认内容不匹配，本次应回复「{raw['expected']}」。"}]
        output.append(result("EMPTY", f"本次等待「{raw['expected']}」，请重新查询售后资格后确认。", context_patch=context))
    elif raw.get("kind") == "cancel":
        trace["planning"]["plan_steps"] = [{"key": "confirmation", "status": "skipped", "detail": "你已取消申请。"}]
        output.append(result("EMPTY", "已取消本次待确认的售后申请。", context_patch=context))
    elif not raw["category"]:
        trace["planning"]["plan_steps"] = [{"key": "purchase", "status": "waiting", "detail": "请先提供商品品类。"}]
        context["planning_pending"] = {
            "kind": "category", "goal": raw, "prompt_turn_id": state["turn_id"],
            "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
        }
        output.append(result("EMPTY", "请告诉我是哪个品类的商品，例如耳机。", context_patch=context))
    else:
        goal = Goal(**raw)
        with runtime.context.application.app_context():
            evidence, metadata = run_plan(goal, runtime.context.customer_id, runtime.context.planning_progress,
                                          UUID(state["turn_id"]))
        trace["planning"] = metadata
        item = evidence.get("item")
        rows = evidence.get("purchase")
        if item:
            output.append(result("OK", f"已定位{goal.period}的订单 {item['order_no']}，商品 {item['name_snapshot']}（{item['sku_snapshot']}）。"))
        elif rows:
            choices = rows[:MAX_CANDIDATES]
            options = "、".join(f"{row['order_no']} {row['sku_snapshot']}（{row['name_snapshot']}）" for row in choices)
            context["planning_pending"] = {"kind": "select", "goal": raw,
                                           "choices": [[row["order_no"], row["sku_snapshot"]] for row in choices]}
            output.append(result("EMPTY", f"找到多件可能的商品。请从以下选项回复订单号和 SKU：{options}。"))
        elif rows is not None:
            output.append(result("EMPTY", f"在你的订单中未找到{goal.period}匹配的商品，请核对购买时间或品类。"))
        for task, service_kind in (("exchange_eligibility", "exchange"), ("return_eligibility", "return")):
            if task not in evidence:
                continue
            checked = evidence[task]
            title = "换货" if service_kind == "exchange" else "退货"
            if not checked:
                output.append(result("UNAVAILABLE", f"暂时无法核实{title}资格，请稍后再试。"))
                continue
            citations = [checked["policy"]] if checked.get("policy") else []
            output.append(result("OK", checked["message"], evidence=citations))
            if checked["decision"] == "eligible" and item:
                context["planning_pending"] = {"kind": "confirm", "service_kind": service_kind,
                                               "order_no": item["order_no"], "sku": item["sku_snapshot"],
                                               "summary": goal.summary, "citations": citations}
        if metadata["limited"]:
            output.append(result("UNAVAILABLE", "本轮查询已达到执行预算，可以继续询问未核实的项目。"))
        if "purchase" in evidence and rows is None and not metadata["limited"]:
            output.append(result("UNAVAILABLE", "历史订单暂时无法核实，请稍后再试。"))
        if "alternatives" in evidence:
            alternatives = evidence["alternatives"]
            if alternatives:
                descriptions = []
                for row in alternatives:
                    specs = "、".join(f"{key} {value}" for key, value in list(row["specs"].items())[:4])
                    details = f"（{specs}）" if specs else "（暂无可比较的参数）"
                    descriptions.append(f"{row['product']['name']} ¥{row['product']['price_cents'] / 100:.2f}{details}")
                basis = f"参考原商品单价 ¥{item['unit_price_cents'] / 100:.2f}。" if item else ""
                output.append(result("OK", f"{basis}同类备选：{'、'.join(descriptions)}。可按参数和价格比较，质量暂无实测数据。",
                                     blocks=[{"type": "product", **row["product"]} for row in alternatives]))
            else:
                output.append(result("EMPTY", "暂未找到符合当前条件的替代商品。"))
        if context["planning_pending"] and context["planning_pending"]["kind"] == "confirm":
            pending = context["planning_pending"]
            output.append(result("EMPTY", f"如需为 {pending['order_no']} 的 {pending['sku']} 提交申请，请回复「{CONFIRMATIONS[pending['service_kind']]}」。"))
        if context["planning_pending"]:
            context["planning_pending"].update(prompt_turn_id=state["turn_id"],
                                               expires_at=(datetime.now(UTC) + timedelta(minutes=15)).isoformat())
            pending = context["planning_pending"]
            if pending["kind"] == "confirm":
                message = CONFIRMATIONS[pending["service_kind"]]
                metadata["plan_steps"].append({"key": "confirmation", "status": "waiting",
                                               "detail": f"订单 {pending['order_no']} · {pending['sku']}。请回复「{message}」。",
                                               "expires_at": pending["expires_at"]})
        output.append(result("OK", context_patch=context))
    if runtime.context.planning_progress:
        runtime.context.planning_progress(trace["planning"])
    trace["nodes"] = [{"node": "planning", "label": NODE_LABELS["planning"], "status": "OK",
                       "elapsed_ms": round((monotonic() - started) * 1000)}]
    return {"remaining": [], "trace": trace, "results": output}


def reply(state: ChatState, compose=None):
    context = dict(state.get("context", {}))
    previous = context.pop("pending", None)
    previous_product = context.pop("product_pending", None)
    if previous and previous["kind"] == "product_search":
        previous_product = previous
    context.pop("policy_focus", None)
    context.pop("ticket_choices", None)
    context["focus"] = []
    route = state["route"]
    context.pop("planning_pending", None)
    exchange = state["route"].get("exchange")
    sections, blocks, citations = [], [], []
    pending = None
    proposal = None
    action = None
    for item in state["results"]:
        data = item["data"]
        if data["text"]:
            sections.append(data["text"])
        blocks.extend(data["blocks"])
        ticket_ids = [block["ticket_no"] for block in data["blocks"] if block.get("type") == "ticket" and block.get("ticket_no")]
        if ticket_ids:
            context["ticket_choices"] = ticket_ids
            context["focus"].append("ticket")
        citations.extend(citation for citation in item["evidence_refs"] if citation not in citations)
        patch = item["context_patch"]
        context.update(patch)
        for key, domain in (("active_order_id", "order"), ("product_filters", "product"), ("policy_focus", "faq")):
            if key in patch:
                context["focus"].append(domain)
        if proposal is None and item["proposal"]:
            proposal = item["proposal"]
        if pending is None and item["pending"]:
            pending = item["pending"]
    if route.get("product_ref") == "":
        context["focus"].append("product")
    if route.get("tracking") or route.get("return_check") or route.get("payment"):
        if not route.get("orders"):
            context.pop("active_order_id", None)
    if proposal is None:
        action = next((item["action_proposal"] for item in state["results"] if item.get("action_proposal")), None)
    if state.get("deferred"):
        names = "、".join(DEFERRED_LABELS.get(name, "其他问题") for name in state["deferred"])
        sections.append(f"本轮最多处理三类问题；{names}可以在下一条消息继续提问。")
    if state["route"].get("defer_return"):
        sections.append("还收到一项退货诉求。请单独发送要退的商品和订单号，避免与这次换货混淆。")
    # Ask for both missing inputs and keep their original expiry if only one is supplied.
    search = next((i["pending"] for i in state["results"]
                   if i["pending"] and i["pending"]["kind"] == "product_search"), None)
    stop = contains(state["text"], ("不用了", "不查了", "算了", "不看了", "不买了", "先不", "不用查"))
    if search and pending and pending["kind"] == "order_lookup" and not pending.get("return_request"):
        context["product_pending"] = {**search, "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat()}
        sections.append("你想找哪一类商品？可以告诉我品类或用途，例如手表、耳机。")
    elif not stop and not pending and not action and not proposal:
        if (previous and previous["kind"] == "order_lookup" and not previous.get("return_request")
                and not route.get("orders") and route.get("product")):
            context["pending"] = previous
        if previous_product and route.get("orders") and not route.get("product"):
            context["product_pending"] = previous_product
    if pending:
        context["pending"] = {**pending, "prompt_turn_id": state.get("turn_id"),
                              "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat()}
        if pending["kind"] == "return_request" and pending.get("confirm"):
            sections.append(f"如果确定要为 {pending['order_no']} 提交退货申请，请回复「确认」。")
        elif pending["kind"] == "order_lookup":
            sections.append("请提供要查物流的订单号。" if exchange and pending.get("tracking")
                            else "请提供要查询的订单号，例如 ORD001。")
        elif pending["kind"] not in {"return_item", "action_confirm", "action_address", "action_order", "action_item"}:
            sections.append("你想找哪一类商品？可以告诉我品类或用途，例如手表、耳机。")
    elif exchange and not state["route"]["tracking"] and previous and previous.get("tracking"):
        context["pending"] = previous
    answer = "\n\n".join(sections)
    if compose and sections and not citations and not proposal and not state.get("planning_goal"):
        try:
            lead = compose({"message": redact(state["text"])[:300],
                            "intents": state["route"].get("intents", []),
                            "statuses": [item["status"] for item in state["results"]],
                            "pending": pending["kind"] if pending else None})
        except Exception as error:
            LOGGER.warning("Reply model unavailable (%s); using template reply", type(error).__name__)
        else:
            if isinstance(lead, str):
                lead = lead.strip()
                introductions = {"我来帮你看看。", "我来帮你核对。"}
                if any(item["status"] == "OK" for item in state["results"]):
                    introductions.update(("我帮你查到了。", "以下是查询结果。"))
                if lead in introductions:
                    answer = f"{lead}\n\n{answer}"
    trace = dict(state.get("trace") or {})
    trace["deferred"] = state.get("deferred") or trace.get("deferred") or []
    trace["evidence_count"] = len(citations)
    trace["block_types"] = sorted({block["type"] for block in blocks})
    trace["action"] = proposal["kind"] if proposal else (action["tool"] if action else None)
    old_summary = context.get("summary_memory") or {}
    context["summary_memory"] = {
        "category": (context.get("product_filters") or {}).get("category") or old_summary.get("category"),
        "recent_intents": list(dict.fromkeys([*state["route"].get("intents", []), *old_summary.get("recent_intents", [])]))[:6],
    }
    payload = {"blocks": blocks, "citations": citations, "trace": trace}
    if pending and pending["kind"] == "action_confirm":
        payload["confirmation"] = {key: context["pending"][key] for key in
                                   ("prompt_turn_id", "action", "order_no", "expected", "expires_at")}
    return {"answer": answer, "payload": payload,
            "context": context, "ticket_proposal": proposal, "action_proposal": action,
            "personalization_used": any(item.get("personalization_used") for item in state["results"])}


def reply_with_ticket_outcome(content, payload, ticket, created=False, rejection=None):
    if ticket is None:
        update = rejection or "未能关联该订单，请核对订单号和下单账户。"
    else:
        payload = {**payload, "trace": {**payload.get("trace", {}), "ticket_no": ticket.ticket_no},
                   "blocks": [*payload["blocks"], ticket_block(ticket)]}
        if created and ticket.kind == "after_sale":
            action = "换货" if ticket.return_case and ticket.return_case.service_kind == "exchange" else "退货"
            update = f"{action}申请已提交，等待客服审核。工单号 {ticket.ticket_no}。"
        elif created:
            update = f"已转人工，工单 {ticket.ticket_no} 正在等待客服受理。"
        else:
            update = f"这项诉求已有工单 {ticket.ticket_no}，可以在工单卡片查看最新进度。"
    return (f"{content}\n\n{update}" if content else update), payload


def reply_with_action_outcome(content, payload, action, value=None, rejection=None):
    tool = action["tool"]
    trace = dict(payload.get("trace") or {})
    trace["action"] = tool
    if value is None:
        update = rejection or "操作未完成，请稍后再试。"
        return (f"{content}\n\n{update}" if content else update), {**payload, "trace": trace}
    if tool == "cancel_order":
        block = {"type": "action", "action": tool, "order_no": value.order_no, "status": "cancelled"}
        update = f"订单 {value.order_no} 已取消。" + ("实付金额待退款，请在我的订单查看进度。" if value.refund_pending else "")
    elif tool == "modify_shipping_address":
        block = {"type": "action", "action": tool, "order_no": value.order_no, "status": "updated",
                 "address": value.address}
        update = f"订单 {value.order_no} 的收货地址已更新。"
    else:
        block = {"type": "action", "action": tool, "order_no": action["params"]["order_no"],
                 "status": "submitted", "ticket_no": value.ticket_no}
        trace["ticket_no"] = value.ticket_no
        update = f"退款申请已提交，工单 {value.ticket_no} 等待客服审核。"
    return (f"{content}\n\n{update}" if content else update), {
        **payload, "trace": trace, "blocks": [*payload.get("blocks", []), block]}


def build_graph(checkpointer, classify=None, compose=None, advisor=None):
    @measured("router")
    def route(state: ChatState, runtime: Runtime[ActorContext]):
        routing_context = dict(state.get("context", {}))
        try:
            with runtime.context.application.app_context():
                categories = available_categories()
        except SQLAlchemyError as error:
            LOGGER.warning("Catalog categories unavailable (%s); routing with text and conversation context", type(error).__name__)
            categories = []
        goal = planner(state["text"], routing_context, categories)
        if goal is not None:
            trace = {"intents": ["dynamic_plan"], "router": "rules", "router_ms": 0,
                     "planning": {"mode": "dynamic", "model_cost_cents": 0}, "nodes": []}
            return {"route": {"intents": ["dynamic_plan"]}, "planning_goal": asdict(goal) if not isinstance(goal, dict) else goal,
                    "remaining": ["planning"], "priority": ["planning"], "deferred": [], "results": [], "trace": trace}
        active_id = routing_context.get("active_order_id")
        if active_id:
            try:
                with runtime.context.application.app_context():
                    number = owned_order_number(runtime.context.customer_id, UUID(active_id))
            except (SQLAlchemyError, ValueError) as error:
                LOGGER.warning("Active order context unavailable (%s)", type(error).__name__)
            else:
                if number:
                    routing_context["active_order_no"] = number
        plan = resolve_route(state["text"], routing_context, categories, classify)
        plan["same_category"] = bool(plan["product"] and len(plan["orders"]) == 1 and not plan["category"]
                                     and not state.get("attachment_id") and not plan["product_filters"]["terms"]
                                     and contains(state["text"], ("同类", "同品类", "同类型", "同款")))
        selected = []
        if plan.get("smalltalk"):
            selected.append("smalltalk")
        if plan.get("action"):
            selected.append("action")
        if plan["same_category"] and not (plan["tracking"] or plan["return_check"] or plan["payment"]):
            plan["lookup_category"] = True
        if plan["tracking"] or plan["return_check"] or plan["payment"] or plan["same_category"]:
            selected.append("order")
        if plan["exchange"]:
            selected.append("exchange")
        if plan["ticket_status"]:
            selected.append("ticket")
        if plan["handoff"]:
            selected.append("handoff")
        if state.get("attachment_id"):
            selected.append("image")
        elif plan["product"]:
            selected.append("product")
        if plan["faq_topics"] and "faq" in plan["intents"] and not plan.get("action"):
            selected.append("faq")
        if not selected:
            selected.append("faq")
        trace = {"intents": plan["intents"], "router": plan.get("router", "rules"),
                 "router_ms": plan.get("router_ms", 0), "nodes": [], "deferred": selected[3:]}
        priority = selected[:3]
        if "image" in priority:
            priority = [*priority, "product"]
        scheduled = selected[:3]
        if plan["same_category"] and "product" in scheduled:
            scheduled = [n for n in scheduled if n != "product"] + ["product"]
        return {"route": plan, "priority": priority, "remaining": scheduled, "deferred": selected[3:], "results": [], "trace": trace}

    def dispatch(state: ChatState):
        return [Send(name, state) for name in state["batch"]]

    def specialist(name, handler):
        def perform(state: ChatState, runtime: Runtime[ActorContext]):
            local = {**state, "remaining": [name], "results": [], "trace": {**state["trace"], "nodes": []}}
            if name == "handoff":
                local["results"] = list(state["results"])
            with expert(name, advisor), span("agent." + name) as event:
                event.update(cycle=state["cycle"], retry=name in state.get("retried", []))
                delta = handler(local, runtime)
                node = delta["trace"]["nodes"][-1]
                event["status"] = node["status"]
                items = delta["results"][len(local["results"]):]
                patch = {k: delta["trace"][k] for k in ("planning", "retrieval", "retrievals")
                         if delta["trace"].get(k) != state["trace"].get(k)}
                return {"reports": [{"name": name, "cycle": state["cycle"], "items": items,
                                     "node": node, "patch": patch, "rejected": any(x.get("rejected") for x in items)}]}
        return perform

    def verifier_node(state: ChatState):
        return verify(state, result)

    @measured("reply")
    def reply_node(state: ChatState):
        return reply(state, compose)

    workflow = StateGraph(ChatState, context_schema=ActorContext)
    workflow.add_node("router", route)
    workflow.add_node("supervisor", supervisor)
    workflow.add_node("verifier", verifier_node)
    handlers = {
        "smalltalk": tool_node(smalltalk_agent, "你好，我是千姬客服，请直接说想处理的问题。"),
        "action": tool_node(action_agent, "订单操作暂时无法完成，请稍后再试。"),
        "order": tool_node(order_agent, "物流或订单信息暂时无法查询，请稍后再试。"),
        "exchange": tool_node(exchange_agent, "换货商品暂时无法核实，请稍后再试。"),
        "ticket": tool_node(ticket_agent, "工单信息暂时无法查询，请稍后再试。"),
        "handoff": tool_node(handoff_agent, "人工工单暂时无法提交，请稍后再试。"),
        "image": image_agent,
        "product": tool_node(product_agent, "商品信息暂时无法查询，请稍后再试。"),
        "faq": tool_node(faq_agent, "店铺政策暂时无法查询，请稍后再试。"),
        "planning": planning_node,
    }
    for name, handler in handlers.items():
        workflow.add_node(name, specialist(name, handler))
        workflow.add_edge(name, "verifier")
    workflow.add_node("reply", reply_node)
    workflow.add_edge(START, "router")
    workflow.add_edge("router", "supervisor")
    workflow.add_conditional_edges("supervisor", dispatch, list(handlers))
    workflow.add_conditional_edges("verifier", lambda s: "supervisor" if s["remaining"] else "reply",
                                   ["supervisor", "reply"])
    workflow.add_edge("reply", END)
    return workflow.compile(checkpointer=checkpointer)

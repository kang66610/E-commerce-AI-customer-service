from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
from time import monotonic
from typing import TypedDict
from uuid import UUID

from flask import Flask
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from ..after_sales import return_eligibility
from ..catalog import available_categories, recommend_products
from ..db import get_db
from ..knowledge import find_faq
from ..models import Conversation, ImageAttachment, Ticket
from ..orders import get_tracking, owned_order_id, owned_order_number
from ..tickets.service import KIND_NAMES, STATUS_NAMES, ticket_block
from ..vision import VisionUnavailable, classify_image
from .router import ORDER, TOPIC_TERMS, contains, resolve_route


LOGGER = logging.getLogger(__name__)
TOOL_NODES = ("order", "ticket", "handoff", "image", "product", "faq")
ORDER_LABELS = {"processing": "待发货", "shipped": "已发货", "delivered": "已送达", "cancelled": "已取消"}
SHIPMENT_LABELS = {"pending": "待揽收", "in_transit": "运输中", "delivered": "已送达", "exception": "物流异常"}
DEFERRED_LABELS = {"order": "订单相关问题", "ticket": "工单查询", "handoff": "人工咨询",
                   "image": "商品图片", "product": "商品推荐", "faq": "店铺政策"}
NODE_LABELS = {"order": "订单 / 物流查询", "ticket": "工单查询", "handoff": "人工工单",
               "image": "图片识别", "product": "商品推荐", "faq": "政策知识库"}


@dataclass(frozen=True)
class ActorContext:
    application: Flask
    customer_id: UUID


class ChatState(TypedDict, total=False):
    text: str
    turn_id: str
    recent_messages: list[dict]
    conversation_id: str
    attachment_id: str | None
    context: dict
    route: dict
    remaining: list[str]
    deferred: list[str]
    results: list[dict]
    answer: str
    payload: dict
    ticket_proposal: dict | None
    trace: dict


def result(status, text="", blocks=None, evidence=None, pending=None, context_patch=None, proposal=None):
    return {"status": status, "data": {"text": text, "blocks": blocks or []}, "evidence_refs": evidence or [],
            "pending": pending, "context_patch": context_patch or {}, "proposal": proposal}


def order_agent(state, customer_id):
    route = state["route"]
    orders = route["orders"]
    texts, blocks, citations, verified = [], [], [], []
    pending = None
    proposal = None
    check = route["return_check"]
    request_return = route["return_request"]
    if not orders or (check and len(orders) > 1):
        pending = {"kind": "order_lookup", "missing_fields": ["order_no"],
                   "tracking": route["tracking"] and not orders, "return_check": check,
                   "return_request": request_return, "return_summary": route["return_summary"]}
    for number in orders:
        tracking = get_tracking(customer_id, number) if route["tracking"] else None
        eligibility = return_eligibility(customer_id, number) if check and len(orders) == 1 else None
        if tracking is None and eligibility is None and (route["tracking"] or (check and len(orders) == 1)):
            texts.append(f"没有查到订单 {number}，请核对订单号及下单账户。")
            continue
        order_id = None
        if tracking is not None or eligibility is not None:
            verified.append(number)
            order_id = owned_order_id(customer_id, number)
        if tracking is not None:
            shipment = tracking["shipment"]
            if shipment is None:
                texts.append(f"{number} {ORDER_LABELS[tracking['status']]}，暂无物流轨迹。")
            else:
                texts.append(f"{number} 的包裹状态为{SHIPMENT_LABELS[shipment['status']]}。")
                blocks.append({"type": "tracking", "order_no": number, **{
                    key: shipment[key] for key in ("carrier", "tracking_no", "status", "last_location", "last_event_at",
                                                   "eta_at", "source", "synced_at")}})
        if eligibility is not None:
            texts.append(f"{number} 的退货资格：{eligibility['message']}")
            if eligibility["policy"]:
                citations.append(eligibility["policy"])
            if request_return and eligibility["decision"] in {"eligible", "manual_review"}:
                proposal = {"kind": "after_sale", "order_no": number,
                            "summary": route["return_summary"] or state["text"], "citations": citations}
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
    status = "OK" if verified else ("NOT_FOUND" if orders and texts else "EMPTY")
    return result(status, "\n".join(texts), blocks, citations, pending, context_patch, proposal)


def handoff_agent(state, customer_id):
    if any(item["proposal"] for item in state["results"]):
        return result("EMPTY")
    route = state["route"]
    order_numbers = route["orders"]
    number = order_numbers[0] if len(order_numbers) == 1 else None
    owned = number is not None and get_tracking(customer_id, number) is not None
    kind = "logistics" if route["tracking"] else "general"
    return result("OK", proposal={"kind": kind, "order_no": number if owned else None, "summary": state["text"]})


def ticket_agent(state, customer_id):
    route = state["route"]
    numbers = route.get("ticket_numbers") or []
    db = get_db()
    eager = (selectinload(Ticket.assignee),)
    if numbers:
        rows = list(db.scalars(select(Ticket).options(*eager).where(
            Ticket.customer_id == customer_id, Ticket.ticket_no.in_(numbers))))
        found = {row.ticket_no: row for row in rows}
        texts = [f"没有查到工单 {number}，请核对工单号。" for number in numbers if number not in found]
        texts.extend(ticket_text(row) for row in rows)
        return result("OK" if rows else "NOT_FOUND", "\n".join(texts),
                      blocks=[ticket_block(row) for row in rows] if len(rows) == 1 else [])
    rows = list(db.scalars(select(Ticket).options(*eager).where(
        Ticket.customer_id == customer_id, Ticket.conversation_id == UUID(state["conversation_id"])
    ).order_by(Ticket.created_at.desc()).limit(3)))
    if not rows:
        return result("EMPTY", "这个会话还没有工单记录。")
    if len(rows) > 1:
        listing = "、".join(f"{row.ticket_no}（{KIND_NAMES[row.kind]}·{STATUS_NAMES[row.status]}）" for row in rows)
        return result("OK", f"这个会话有多张工单：{listing}。请回复要查询的工单号。")
    return result("OK", ticket_text(rows[0]), [ticket_block(rows[0])])


def ticket_text(ticket):
    parts = [f"工单 {ticket.ticket_no}（{KIND_NAMES[ticket.kind]}）当前状态：{STATUS_NAMES[ticket.status]}。"]
    if ticket.assignee is not None:
        parts.append(f"受理人：{ticket.assignee.display_name}。")
    if ticket.resolution:
        parts.append(f"处理结果：{ticket.resolution}")
    parts.append(f"最近更新：{readable_time(ticket.updated_at)}。")
    return "".join(parts)


def readable_time(value):
    return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def product_agent(state, _customer_id):
    route = state["route"]
    filters = route["product_filters"]
    budget = filters["max_price_cents"]
    if route["need_category"]:
        return result("EMPTY", pending={"kind": "product_search", "missing_fields": ["product_category"],
                                        "max_price_cents": budget})
    category = filters["category"]
    term = filters["terms"][0] if filters["terms"] else None
    attributes = filters["attributes"]
    rows = recommend_products(category=category, term=term, max_price_cents=budget, attributes=attributes)
    context = {"category": category, "terms": filters["terms"], "attributes": attributes,
               "max_price_cents": budget}
    if not rows:
        return result("EMPTY", "目前没有找到符合这些条件的在售商品。可以告诉我愿意放宽的价格或规格。",
                      context_patch={"product_filters": context})
    context["reference_price_cents"] = rows[0]["price_cents"]
    blocks = [{"type": "product", "currency": "CNY", **row} for row in rows]
    label = "找到以下符合条件的在售商品。" if category or term or budget is not None else "当前可查看以下在售商品。"
    return result("OK", label, blocks, context_patch={"product_filters": context})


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
    with actor.application.app_context():
        preferred = recommend_products(category, feature, budget, brand=brand, limit=3) if brand or feature else []
        candidates = recommend_products(category, max_price_cents=budget, limit=3)
    rows = list({row["sku"]: row for row in preferred + candidates}.values())[:3]
    if not rows:
        return result("EMPTY", f"暂未找到符合条件的在售{category}。可以补充型号或调整预算。")
    basis = f"照片看起来像{category}。" if category == identified else f"按你填写的品类「{category}」查找。"
    return result("OK", f"{basis}以下是店内的同类候选，可再核对品牌、型号和规格。",
                  blocks=[{"type": "product", "currency": "CNY", **row} for row in rows],
                  context_patch={"product_filters": {"category": category, "terms": [], "max_price_cents": budget,
                                                    "reference_price_cents": rows[0]["price_cents"]}})


def image_agent(state, runtime: Runtime[ActorContext]):
    started = monotonic()
    try:
        evidence = image_evidence(state, runtime.context)
    except SQLAlchemyError as error:
        LOGGER.warning("Image matching read failed (%s)", type(error).__name__)
        evidence = result("UNAVAILABLE", "暂时无法读取图片或商品信息，请稍后再试。")
    trace = dict(state.get("trace") or {})
    trace["nodes"] = [*trace.get("nodes", []), {
        "node": "image", "label": NODE_LABELS["image"], "status": evidence["status"],
        "elapsed_ms": round((monotonic() - started) * 1000)}]
    return {"remaining": state["remaining"][1:], "results": [*state["results"], evidence], "trace": trace}


def faq_agent(state, _customer_id):
    content = state["text"]
    route = state["route"]
    category = route["category"] or ""
    topics = route["faq_topics"]
    # Order-specific answers cite the version in force at purchase.
    if route["return_check"] and not contains(content, ("现在的", "当前政策", "通用")) and any(
        citation["article_key"] == "return-policy" for item in state["results"] for citation in item["evidence_refs"]
    ):
        topics = [topic for topic in topics if topic != "return"]
        if not topics:
            return result("EMPTY")
    found = []
    for topic in topics:
        term = next((key for key in TOPIC_TERMS.get(topic, ()) if key in content), "")
        matches = find_faq(term=term, topic=topic, category=category, limit=1)["items"]
        if not matches and term:
            matches = find_faq(topic=topic, category=category, limit=1)["items"]
        found.extend(matches)
    if not topics:
        term = content.strip("，。！？?! ").removeprefix("请问").removesuffix("吗").strip()
        if term:
            found = find_faq(term=term, category=category, limit=3)["items"]
    if not found:
        return result("NO_EVIDENCE", "暂未找到相关的店铺政策。" if topics
                      else "可以问我商品、订单物流或店铺政策，例如「推荐一款手表」。")
    texts = [f"{row['title']}\n{row['body'][:450]}{'…' if len(row['body']) > 450 else ''}" for row in found]
    citations = [{key: row[key] for key in ("article_key", "title", "version_no", "effective_from")} for row in found]
    return result("OK", "\n\n".join(texts), evidence=citations)


def tool_node(agent, unavailable):
    def run(state: ChatState, runtime: Runtime[ActorContext]):
        started = monotonic()
        try:
            with runtime.context.application.app_context():
                evidence = agent(state, runtime.context.customer_id)
        except SQLAlchemyError as error:
            LOGGER.warning("Text support read failed in %s (%s)", agent.__name__, type(error).__name__)
            evidence = result("UNAVAILABLE", unavailable)
        name = agent.__name__.removesuffix("_agent")
        trace = dict(state.get("trace") or {})
        trace["nodes"] = [*trace.get("nodes", []), {
            "node": name, "label": NODE_LABELS.get(name, name), "status": evidence["status"],
            "elapsed_ms": round((monotonic() - started) * 1000)}]
        return {"remaining": state["remaining"][1:], "results": [*state["results"], evidence], "trace": trace}

    return run


def reply(state: ChatState, compose=None):
    context = dict(state.get("context", {}))
    context.pop("pending", None)
    sections, blocks, citations = [], [], []
    pending = None
    proposal = None
    for item in state["results"]:
        data = item["data"]
        if data["text"]:
            sections.append(data["text"])
        blocks.extend(data["blocks"])
        citations.extend(citation for citation in item["evidence_refs"] if citation not in citations)
        context.update(item["context_patch"])
        if proposal is None and item["proposal"]:
            proposal = item["proposal"]
        if pending is None and item["pending"]:
            pending = item["pending"]
    if state.get("deferred"):
        names = "、".join(DEFERRED_LABELS.get(name, "其他问题") for name in state["deferred"])
        sections.append(f"本轮最多处理三类问题；{names}可以在下一条消息继续提问。")
    if pending:
        context["pending"] = {**pending, "prompt_turn_id": state.get("turn_id"),
                              "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat()}
        if pending["kind"] == "return_request" and pending.get("confirm"):
            sections.append(f"如果确定要为 {pending['order_no']} 提交退货申请，请回复「确认」。")
        elif pending["kind"] == "order_lookup":
            sections.append("请提供要查询的订单号，例如 ORD001。")
        else:
            sections.append("你想找哪一类商品？可以告诉我品类或用途，例如手表、耳机。")
    answer = "\n\n".join(sections)
    if compose and sections:
        try:
            lead = compose({"message": ORDER.sub("[订单号]", state["text"][:300]),
                            "intents": state["route"].get("intents", []),
                            "statuses": [item["status"] for item in state["results"]],
                            "pending": pending["kind"] if pending else None})
        except Exception as error:
            LOGGER.warning("Reply model unavailable (%s); using template reply", type(error).__name__)
        else:
            if isinstance(lead, str) and lead.strip():
                answer = f"{lead.strip().replace(chr(10), ' ')[:80]}\n\n{answer}"
    trace = dict(state.get("trace") or {})
    trace["deferred"] = state.get("deferred") or trace.get("deferred") or []
    trace["evidence_count"] = len(citations)
    trace["block_types"] = sorted({block["type"] for block in blocks})
    trace["action"] = proposal["kind"] if proposal else None
    return {"answer": answer, "payload": {"blocks": blocks, "citations": citations, "trace": trace},
            "context": context, "ticket_proposal": proposal}


def build_graph(checkpointer, classify=None, compose=None):
    def route(state: ChatState, runtime: Runtime[ActorContext]):
        routing_context = dict(state.get("context", {}))
        try:
            with runtime.context.application.app_context():
                categories = available_categories()
        except SQLAlchemyError as error:
            LOGGER.warning("Catalog categories unavailable (%s); routing with text and conversation context", type(error).__name__)
            categories = []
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
        selected = []
        if plan["tracking"] or plan["return_check"]:
            selected.append("order")
        if plan["ticket_status"]:
            selected.append("ticket")
        if plan["handoff"]:
            selected.append("handoff")
        if state.get("attachment_id"):
            selected.append("image")
        elif plan["product"]:
            selected.append("product")
        if plan["faq_topics"] or not selected:
            selected.append("faq")
        trace = {"intents": plan["intents"], "router": plan.get("router", "rules"),
                 "router_ms": plan.get("router_ms", 0), "nodes": [], "deferred": selected[3:]}
        return {"route": plan, "remaining": selected[:3], "deferred": selected[3:], "results": [], "trace": trace}

    def next_step(state: ChatState):
        return state["remaining"][0] if state["remaining"] else "reply"

    def reply_node(state: ChatState):
        return reply(state, compose)

    workflow = StateGraph(ChatState, context_schema=ActorContext)
    workflow.add_node("router", route)
    workflow.add_node("order", tool_node(order_agent, "物流或订单信息暂时无法查询，请稍后再试。"))
    workflow.add_node("ticket", tool_node(ticket_agent, "工单信息暂时无法查询，请稍后再试。"))
    workflow.add_node("handoff", tool_node(handoff_agent, "人工工单暂时无法提交，请稍后再试。"))
    workflow.add_node("image", image_agent)
    workflow.add_node("product", tool_node(product_agent, "商品信息暂时无法查询，请稍后再试。"))
    workflow.add_node("faq", tool_node(faq_agent, "店铺政策暂时无法查询，请稍后再试。"))
    workflow.add_node("reply", reply_node)
    workflow.add_edge(START, "router")
    next_nodes = {name: name for name in (*TOOL_NODES, "reply")}
    for source in ("router", *TOOL_NODES):
        workflow.add_conditional_edges(source, next_step, next_nodes)
    workflow.add_edge("reply", END)
    return workflow.compile(checkpointer=checkpointer)

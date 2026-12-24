import csv
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import StringIO

from flask import Blueprint, Response, abort, request
from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.orm import Session

from .auth import require_roles
from .db import get_db
from .evaluation import evaluation_rows, release_gate, summarize
from .knowledge import current_version_conditions
from .model_usage import summarize_usage
from .models import (TraceAttempt, Article, ArticleVersion, ChatTurn, Conversation, Message, Order, Product, ReturnCase,
                     ChatTurnEvent, KbRetrievalLog, ToolCall,
                     EXCHANGE_STATES, ReturnEvent, RETURN_STATES, Shipment, Ticket)
from .returns import RETURN_LABELS
from .orders import utc_time
from .tickets.service import KIND_NAMES, OPEN_TICKET_STATUSES, STATUS_NAMES


analytics = Blueprint("analytics", __name__, url_prefix="/api/v1/admin/analytics")
SHOP_TZ = timezone(timedelta(hours=8))
ORDER_STATES = {"processing": "待发货", "shipped": "已发货", "delivered": "已送达", "cancelled": "已取消"}
SHIPMENT_STATES = {"pending": "待揽收", "in_transit": "运输中", "delivered": "已签收", "exception": "异常"}
TURN_STATES = {"queued": "排队", "running": "处理中", "completed": "已完成", "failed": "失败"}
ROUTERS = {"rules": "规则路由", "model": "模型路由", "fallback": "降级路由", "unknown": "未记录"}
TOPICS = {"return": "售后政策", "promotion": "优惠活动", "delivery": "配送物流", "account": "账户订单", "general": "常见问题"}
REVIEW_SCENARIOS = {"product": "商品推荐", "tracking": "物流查询", "policy": "政策问答", "multi_intent": "多意图",
                    "after_sale": "售后", "handoff": "人工交接", "failure_recovery": "故障恢复",
                    "access_control": "访问权限", "image": "图片找商品"}


def requested_period(now):
    end = now.astimezone(SHOP_TZ).date()

    def parse(key, default):
        value = request.args.get(key)
        if value is None:
            return default
        try:
            day = date.fromisoformat(value)
        except ValueError:
            abort(400, description="日期格式应为 YYYY-MM-DD。")
        if day.isoformat() != value:
            abort(400, description="日期格式应为 YYYY-MM-DD。")
        return day

    end = parse("end", end)
    start = parse("start", date.fromordinal(max(2, end.toordinal() - 29)))
    if not 0 <= (end - start).days < 90 or start == date.min or end == date.max:
        abort(400, description="请选择不超过 90 天的有效日期范围。")
    return start, end


def series(rows, labels):
    counts = {key: count for key, count in rows}
    return [{"key": key, "label": label, "count": counts.get(key, 0)} for key, label in labels.items()]


def snapshot(db, start, end, now):
    start_at = datetime.combine(start, time.min, SHOP_TZ).astimezone(UTC)
    end_at = datetime.combine(end + timedelta(days=1), time.min, SHOP_TZ).astimezone(UTC)
    sqlite = db.get_bind().dialect.name == "sqlite"

    def period(column):
        return column >= start_at, column < end_at

    def local_day(column):
        return func.date(column, "+8 hours") if sqlite else cast(func.timezone("Asia/Shanghai", column), Date)

    daily = {(start + timedelta(days=offset)).isoformat():
             {"orders": 0, "order_value_cents": 0, "paid_cents": 0, "conversations": 0,
              "turns": 0, "tickets": 0, "open_tickets": 0, "returns": 0, "refund_cents": 0}
             for offset in range((end - start).days + 1)}

    order_day = local_day(Order.placed_at)
    for day, count, value, paid in db.execute(
        select(order_day, func.count(Order.id),
               func.coalesce(func.sum(case((Order.status != "cancelled", Order.total_cents), else_=0)), 0),
               func.coalesce(func.sum(Order.paid_cents), 0))
        .where(*period(Order.placed_at)).group_by(order_day)
    ):
        daily[str(day)].update(orders=count, order_value_cents=value, paid_cents=paid)

    for key, model in (("conversations", Conversation), ("turns", ChatTurn), ("tickets", Ticket), ("returns", ReturnCase)):
        day = local_day(model.created_at)
        for bucket, count in db.execute(select(day, func.count(model.id)).where(*period(model.created_at)).group_by(day)):
            daily[str(bucket)][key] = count

    # Count the first confirmation once, even when the provider receipt is checked again.
    refunds = (select(ReturnEvent.case_id, func.min(ReturnEvent.created_at).label("confirmed_at"))
               .where(ReturnEvent.status == "refunded", ReturnEvent.created_at < end_at)
               .group_by(ReturnEvent.case_id).subquery())
    refund_day = local_day(refunds.c.confirmed_at)
    for day, value in db.execute(select(refund_day, func.sum(ReturnCase.amount_cents))
                                 .join(ReturnCase, ReturnCase.id == refunds.c.case_id)
                                 .where(*period(refunds.c.confirmed_at)).group_by(refund_day)):
        daily[str(day)]["refund_cents"] = value or 0
    cancelled_day = local_day(Order.cancel_refunded_at)
    for day, value in db.execute(select(cancelled_day, func.sum(Order.paid_cents)).where(
            Order.cancel_refund_status == "refunded", *period(Order.cancel_refunded_at)).group_by(cancelled_day)):
        daily[str(day)]["refund_cents"] += value or 0

    summary = {key: sum(row[key] for row in daily.values()) for key in next(iter(daily.values()))}
    active, low = db.execute(select(func.count(Product.id),
                                func.count(case((Product.stock_qty <= 5, Product.id))))
                             .where(Product.status == "active")).one()
    summary.update(active_products=active, low_stock=low)
    ticket_day = local_day(Ticket.created_at)
    for day, count in db.execute(select(ticket_day, func.count(Ticket.id)).where(
            *period(Ticket.created_at), Ticket.status.in_(OPEN_TICKET_STATUSES)).group_by(ticket_day)):
        daily[str(day)]["open_tickets"] = count
    summary["open_tickets"] = sum(row["open_tickets"] for row in daily.values())
    summary["overdue_tickets"] = db.scalar(select(func.count(Ticket.id)).where(
        *period(Ticket.created_at), Ticket.status.in_(OPEN_TICKET_STATUSES), Ticket.first_response_at.is_(None),
        Ticket.first_response_due_at <= now))
    summary["image_turns"] = db.scalar(select(func.count(Message.id)).where(
        *period(Message.created_at), Message.role == "customer", Message.attachment_id.is_not(None),
        Message.turn_id.is_not(None)))
    summary["policy_replies"] = db.scalar(select(func.count(Message.id)).where(
        *period(Message.created_at), Message.role == "assistant",
        Message.payload_json["citations"][0]["version_no"].as_integer().is_not(None)))

    def status_rows(model, column):
        return db.execute(select(model.status, func.count(model.id)).where(*period(column)).group_by(model.status))

    shipment_rows = db.execute(select(Shipment.status, func.count(Shipment.id)).join(Order)
                               .where(*period(Order.placed_at)).group_by(Shipment.status))
    shipment = series(shipment_rows, SHIPMENT_STATES)
    shipment.append({"key": "untracked", "label": "暂无运单",
                     "count": summary["orders"] - sum(row["count"] for row in shipment)})
    kinds = db.execute(select(Ticket.kind, func.count(Ticket.id))
                       .where(*period(Ticket.created_at)).group_by(Ticket.kind))
    router = func.coalesce(Message.payload_json["trace"]["router"].as_string(), "unknown")
    route_rows = db.execute(select(router, func.count(Message.id)).where(
        *period(Message.created_at), Message.role == "assistant", Message.turn_id.is_not(None)).group_by(router))
    published = series(db.execute(select(Article.topic, func.count(ArticleVersion.id)).join(ArticleVersion)
                                  .where(*current_version_conditions(now)).group_by(Article.topic)), TOPICS)
    summary["published_articles"] = sum(row["count"] for row in published)
    categories = [{"key": category, "label": category, "count": count} for category, count in db.execute(
        select(Product.category, func.count(Product.id)).where(Product.status == "active")
        .group_by(Product.category).order_by(func.count(Product.id).desc(), Product.category))]

    samples = evaluation_rows(db, start_at, end_at, only_labeled=True, include_seeded=True)
    sale_states = {key: count for key, count in status_rows(ReturnCase, ReturnCase.created_at)}
    sale_labels = {key: RETURN_LABELS[key] for key in RETURN_STATES + EXCHANGE_STATES
                   if key in RETURN_STATES or key in sale_states}
    reviewed = [row for row in samples if row["origin"] == "reviewed"]
    reviewed_report = release_gate(reviewed, summarize(reviewed))
    coverage = {key: 0 for key in REVIEW_SCENARIOS}
    for row in samples:
        if row["scenario"] in coverage:
            coverage[row["scenario"]] += 1
    return {
        "start": start.isoformat(), "end": end.isoformat(), "as_of": now.isoformat(), "timezone": "Asia/Shanghai",
        "market_demo_orders": db.scalar(select(func.count(Order.id)).where(
            *period(Order.placed_at), Order.order_no.like("ORDZM%"))),
        "daily": [{"date": bucket, **values} for bucket, values in daily.items()], "summary": summary,
        "breakdown": {
            "orders": series(status_rows(Order, Order.placed_at), ORDER_STATES), "shipments": shipment,
            "turns": series(status_rows(ChatTurn, ChatTurn.created_at), TURN_STATES), "routers": series(route_rows, ROUTERS),
            "tickets": series(status_rows(Ticket, Ticket.created_at), STATUS_NAMES), "ticket_kinds": series(kinds, KIND_NAMES),
            "returns": series(sale_states.items(), sale_labels),
            "knowledge": published, "categories": categories, "review_scenarios": series(coverage.items(), REVIEW_SCENARIOS),
        },
        "quality": summarize(samples), "release_gate": {"reviewed_samples": len(reviewed), **reviewed_report},
    }


def current_snapshot():
    now = datetime.now(UTC)
    start, end = requested_period(now)
    engine = get_db().get_bind()
    if engine.dialect.name == "postgresql":
        engine = engine.execution_options(isolation_level="REPEATABLE READ")
    with Session(engine) as db:
        return snapshot(db, start, end, now)


@analytics.get("")
@require_roles("admin")
def dashboard():
    return current_snapshot()


@analytics.get("/insights")
@require_roles("admin")
def insights():
    now = datetime.now(UTC)
    start, end = requested_period(now)
    days = (end - start).days + 1
    if start.toordinal() <= days + 1:
        abort(400, description="无法计算上期日期。")
    db = get_db()
    previous = snapshot(db, start - timedelta(days=days), start - timedelta(days=1), now)
    lower = datetime.combine(start, time.min, SHOP_TZ).astimezone(UTC)
    upper = datetime.combine(end + timedelta(days=1), time.min, SHOP_TZ).astimezone(UTC)
    # Keep drill-down data bounded. Never send message bodies or tool parameters.
    cohort = (select(ChatTurn.id).where(ChatTurn.created_at >= lower, ChatTurn.created_at < upper)
              .order_by(ChatTurn.created_at.desc(), ChatTurn.id).limit(5001).cte())
    first = (select(ChatTurnEvent.turn_id, func.min(ChatTurnEvent.created_at).label("at"))
             .join(cohort, cohort.c.id == ChatTurnEvent.turn_id)
             .where(ChatTurnEvent.event_type == "delta").group_by(ChatTurnEvent.turn_id).subquery())
    rows = db.execute(select(ChatTurn.id, ChatTurn.created_at, ChatTurn.finished_at, ChatTurn.status,
                             ChatTurn.resolved_feedback, Message.payload_json["trace"], Ticket.kind, first.c.at)
                      .join(cohort, cohort.c.id == ChatTurn.id)
                      .outerjoin(Message, (Message.turn_id == ChatTurn.id) & (Message.role == "assistant"))
                      .outerjoin(Ticket, Ticket.source_turn_id == ChatTurn.id)
                      .outerjoin(first, first.c.turn_id == ChatTurn.id)
                      .order_by(ChatTurn.created_at.desc(), ChatTurn.id)).all()
    turns = {}
    for tid, created, finished, status, feedback, trace, kind, delta in rows[:5000]:
        started = utc_time(created)
        local = started.astimezone(SHOP_TZ)
        trace = trace or {}
        turns[tid] = dict(id=str(tid), date=local.date().isoformat(), hour=local.hour, weekday=local.weekday(),
                          status=status, feedback=feedback, ticket=kind, intents=trace.get("intents") or [],
                          router=trace.get("router") or "unknown", tools=[], retrieval=[],
                          elapsed=max(0, round((utc_time(finished)-started).total_seconds()*1000)) if finished else None,
                          first=max(0, round((utc_time(delta)-started).total_seconds()*1000)) if delta else None)
    for tid, spans in db.execute(select(TraceAttempt.turn_id, TraceAttempt.spans)
                                 .join(cohort, cohort.c.id == TraceAttempt.turn_id)):
        if tid in turns and spans:
            usage = summarize_usage(spans)
            if usage["calls"]:
                totals = turns[tid].setdefault("usage", {})
                for key, value in usage.items():
                    totals[key] = totals.get(key, 0) + value
    for tid, name, status, ms, cost in db.execute(select(
            ToolCall.turn_id, ToolCall.tool_name, ToolCall.status, ToolCall.elapsed_ms, ToolCall.cost_cents)
            .join(cohort, cohort.c.id == ToolCall.turn_id)):
        if tid in turns:
            turns[tid]["tools"].append(dict(name=name, status=status, ms=ms, cost=cost))
    for tid, hit in db.execute(select(KbRetrievalLog.turn_id, KbRetrievalLog.hit)
                               .join(cohort, cohort.c.id == KbRetrievalLog.turn_id)):
        if tid in turns:
            turns[tid]["retrieval"].append(hit)
    return {"previous": previous["summary"], "from": previous["start"], "to": previous["end"],
            "turns": list(turns.values()), "limited": len(rows) > 5000}


def spreadsheet_text(value):
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value


@analytics.get("/report")
@require_roles("admin")
def report():
    data = current_snapshot()
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["起始日期", "结束日期", "报表时间", "时区"])
    writer.writerow([data["start"], data["end"], data["as_of"], data["timezone"]])
    writer.writerow([])
    writer.writerow(["统计指标", "数值"])
    highlights = {"orders": "订单数", "active_products": "当前在售商品", "low_stock": "当前低库存商品",
                  "conversations": "会话", "turns": "客服回合", "open_tickets": "待处理工单",
                  "overdue_tickets": "首响超时工单", "returns": "售后申请", "image_turns": "图片咨询",
                  "policy_replies": "引用政策的回复", "published_articles": "当前生效知识条目"}
    for key, label in highlights.items():
        writer.writerow([label, data["summary"][key]])
    writer.writerow([])
    writer.writerow(["日期", "订单", "订单金额（元）", "已登记实付（元）", "会话", "客服回合", "工单", "售后", "退款金额（元）"])
    for day in data["daily"]:
        writer.writerow([day["date"], day["orders"], Decimal(day["order_value_cents"]) / 100,
                         Decimal(day["paid_cents"]) / 100, day["conversations"], day["turns"], day["tickets"],
                         day["returns"], Decimal(day["refund_cents"]) / 100])
    writer.writerow([])
    writer.writerow(["统计维度", "名称", "数量"])
    dimensions = {"orders": "订单状态", "shipments": "运单状态", "turns": "客服回合", "routers": "客服路由",
                  "tickets": "工单状态", "ticket_kinds": "工单类别", "returns": "售后进度",
                  "knowledge": "知识库", "categories": "在售品类", "review_scenarios": "评测场景"}
    for key, items in data["breakdown"].items():
        for row in items:
            writer.writerow([dimensions[key], spreadsheet_text(row["label"]), row["count"]])
    writer.writerow([])
    writer.writerow(["评测指标", "结果", "样本量"])
    rates = {"business_accuracy": "业务正确率", "incorrect_escalation": "误转人工率", "missed_escalation": "漏转人工率",
             "repeat_contact": "重复咨询率", "automatic_resolution": "自动解决率", "top3_sku": "图片候选 Top 3"}
    for key, name in rates.items():
        measure = data["quality"][key]
        writer.writerow([name, f"{measure['rate']:.2%}" if measure["rate"] is not None else None, measure["total"]])
    for key, label, count in (("p95_ms", "客服回合 P95（毫秒）", "latency_samples"),
                              ("human_first_response_p95_ms", "人工首响 P95（毫秒）", "human_first_response_samples")):
        writer.writerow([label, data["quality"][key], data["quality"][count]])
    writer.writerow(["正式上线门槛", "通过" if data["release_gate"]["passed"] else "未通过",
                     data["release_gate"]["reviewed_samples"]])
    return Response("\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="qianji-{data["start"]}-{data["end"]}.csv"'})

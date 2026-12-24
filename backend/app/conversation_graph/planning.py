"""Bounded planning for conditional after-sales and replacement recommendations."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from time import monotonic

from sqlalchemy import case, select
from sqlalchemy.exc import SQLAlchemyError

from ..tracing import span
from .supervisor import authorize, expert
from ..catalog import available_products, product_json
from ..db import get_db
from ..models import Order, OrderItem, Product
from ..tools import ToolError, read_tool
from .router import BUDGET, CATEGORY_ATTRIBUTES, contains, price_cents, valid_pending


MAX_STEPS = 8
MAX_TOOL_CALLS = 5
TIME_BUDGET_SECONDS = 5
MAX_CANDIDATES = 5
CONFIRMATIONS = {"exchange": "确认换货", "return": "确认退货"}


@dataclass(frozen=True)
class Goal:
    category: str | None
    period: str
    exchange: bool
    allow_return: bool
    recommend: bool
    higher_price: bool
    budget_cents: int | None
    summary: str
    selected: tuple[str, str] | None = None


def planner(content, context, categories):
    pending = valid_pending(context, "planning_pending")
    normalized = content.strip(" 。！!\n")
    known_categories = set(categories) | CATEGORY_ATTRIBUTES.keys()
    if pending and pending["kind"] == "category" and normalized in known_categories:
        return Goal(**{**pending["goal"], "category": normalized})
    if pending and pending["kind"] == "confirm":
        if normalized == CONFIRMATIONS[pending["service_kind"]]:
            return pending
        if normalized in CONFIRMATIONS.values():
            return {"kind": "mismatch", "expected": CONFIRMATIONS[pending["service_kind"]]}
        if normalized in {"取消", "取消售后", "算了"}:
            return {"kind": "cancel"}
    if pending and pending["kind"] == "select":
        selection = normalized.upper().replace("，", " ").replace(",", " ").split()
        if len(selection) == 2 and selection in pending["choices"]:
            return Goal(**pending["goal"], selected=tuple(selection))
    exchange = "换货" in content
    conditional = contains(content, ("如果", "要是", "假如", "能换就", "能换货就", "可以换就"))
    prior_purchase = contains(content, ("上周", "本周", "上次买", "之前买", "最近买", "前几天买"))
    recommend = contains(content, ("推荐", "替代款", "换个型号"))
    after_sale = exchange or contains(content, ("退货", "能不能退", "可以退吗"))
    if not ((conditional and exchange) or (prior_purchase and after_sale and recommend)):
        return None
    # These utterances belong to the read-only policy path.
    if contains(content, ("不要换", "不想换", "先别换", "别帮我换", "取消换货")):
        return None
    category = next((name for name in sorted(known_categories, key=lambda name: (-len(name), name)) if name in content), None)
    budget = BUDGET.search(content)
    return Goal(category, "上周" if "上周" in content else "本周" if "本周" in content else "最近30天",
                exchange, "退货" in content or "能不能退" in content or "帮我退" in content,
                recommend, contains(content, ("贵一点", "贵一些", "加点预算", "价格高一点")),
                price_cents(budget[1] or budget[2]) if budget else None, content)


def purchase_window(period):
    now = datetime.now(timezone(timedelta(hours=8)))
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "上周":
        return monday - timedelta(days=7), monday
    if period == "本周":
        return monday, now
    return now - timedelta(days=30), now


def find_purchase(customer_id, goal):
    start, end = purchase_window(goal.period)
    query = (select(Order.order_no, OrderItem.sku_snapshot, OrderItem.name_snapshot,
                    OrderItem.category_snapshot, OrderItem.unit_price_cents)
             .join(OrderItem).where(Order.customer_id == customer_id, Order.status != "cancelled",
                                    Order.placed_at >= start.astimezone(UTC), Order.placed_at < end.astimezone(UTC)))
    if goal.category:
        query = query.where(OrderItem.category_snapshot == goal.category)
    if goal.selected:
        number, sku = goal.selected
        query = query.where(Order.order_no == number, OrderItem.sku_snapshot == sku)
    return [dict(row) for row in get_db().execute(query.order_by(
        Order.placed_at.desc(), Order.order_no, OrderItem.sku_snapshot).limit(MAX_CANDIDATES + 1)).mappings()]


def compare_products(goal, purchase):
    category = purchase["category_snapshot"] if purchase else goal.category
    if not category:
        return []
    query = available_products().where(Product.category == category)
    preference = []
    if purchase:
        query = query.where(Product.sku != purchase["sku_snapshot"])
        if goal.higher_price:
            preference.append(case((Product.price_cents > purchase["unit_price_cents"], 0), else_=1))
    if goal.budget_cents is not None:
        query = query.where(Product.price_cents <= goal.budget_cents)
    rows = get_db().scalars(query.order_by(*preference, Product.price_cents, Product.sku).limit(3))
    return [{"product": product_json(row), "specs": row.attributes_json or {}} for row in rows]


def execute_task(name, customer_id, goal, evidence, turn_id=None, timeout_ms=None):
    if name == "purchase":
        authorize("query_purchase_history")
        return read_tool("query_purchase_history", customer_id, {
            "period": goal.period, "category": goal.category, "selected": tuple(goal.selected) if goal.selected else None,
        }, turn_id=turn_id, timeout_ms=timeout_ms, allow_retry=False)
    purchase = evidence.get("item")
    if name == "alternatives":
        authorize("compare_products")
        return read_tool("compare_products", customer_id, {
            "category": goal.category, "purchase": purchase, "higher_price": goal.higher_price, "budget_cents": goal.budget_cents,
        }, turn_id=turn_id, timeout_ms=timeout_ms, allow_retry=False)
    if name in {"exchange_eligibility", "return_eligibility"} and purchase:
        authorize("check_" + name)
        return read_tool("check_" + name, customer_id, {
            "order_no": purchase["order_no"], "sku": purchase["sku_snapshot"],
        }, turn_id=turn_id, timeout_ms=timeout_ms, allow_retry=False)
    raise ValueError("Tool or dependency is not allowed.")


def verifier(task, value):
    if task == "purchase":
        return value if isinstance(value, list) and all(
            isinstance(row, dict) and row.get("order_no") and row.get("sku_snapshot") and row.get("name_snapshot")
            and isinstance(row.get("unit_price_cents"), int) for row in value
        ) else None
    if task == "alternatives":
        return value if isinstance(value, list) and all(
            isinstance(row, dict) and isinstance(row.get("product"), dict)
            and row["product"].get("in_stock") and row["product"].get("sku") and isinstance(row.get("specs"), dict)
            for row in value
        ) else None
    if (not isinstance(value, dict) or value.get("decision") not in ("eligible", "ineligible", "manual_review")
            or not value.get("message")):
        return None
    if task == "return_eligibility" and value["decision"] == "eligible" and not value.get("policy"):
        return None
    return value


def replan(task, goal, evidence):
    if task == "purchase":
        tasks = []
        if evidence.get("item"):
            tasks.append("exchange_eligibility" if goal.exchange else "return_eligibility")
        if goal.recommend:
            tasks.append("alternatives")
        return tasks
    if task == "exchange_eligibility":
        result = evidence[task]
        if result and result["decision"] == "ineligible" and goal.allow_return:
            return ["return_eligibility"]
    return []


def run_plan(goal, customer_id, progress=None, turn_id=None):
    deadline = monotonic() + TIME_BUDGET_SECONDS
    queue = ["purchase"]
    executed, evidence = [], {}
    limited = False
    steps = 0
    plan_steps = {"purchase": {"key": "purchase", "status": "pending"}}
    for key, enabled in (("exchange_eligibility", goal.exchange),
                         ("return_eligibility", not goal.exchange or goal.allow_return),
                         ("alternatives", goal.recommend)):
        if enabled:
            plan_steps[key] = {"key": key, "status": "pending"}

    def update(key, status, detail=None):
        step = {**plan_steps[key], "status": status}
        if detail:
            step["detail"] = "。".join(filter(None, (step.get("detail", "").rstrip("。"), detail)))
        plan_steps[key] = step
        if progress:
            progress({"mode": "dynamic", "plan_steps": list(plan_steps.values())})

    while queue:
        remaining_ms = int((deadline - monotonic()) * 1000)
        if steps + 2 > MAX_STEPS or len(executed) >= MAX_TOOL_CALLS or remaining_ms <= 0:
            limited = True
            break
        task = queue.pop(0)
        if task in evidence:
            continue
        steps += 2  # tool execution and evidence verification
        executed.append(task)
        update(task, "running")
        db = get_db()
        try:
            role = "eligibility" if task.endswith("_eligibility") else task
            with expert(role), span("delegate." + task) as event:
                evidence[task] = verifier(task, execute_task(task, customer_id, goal, evidence, turn_id, remaining_ms))
                event["status"] = "OK" if evidence[task] is not None else "UNAVAILABLE"
        except ToolError:
            evidence[task] = None
        except SQLAlchemyError:
            db.rollback()
            evidence[task] = None
        if monotonic() >= deadline:
            evidence[task] = None
            update(task, "blocked", "本轮查询已达到时间预算。")
            limited = True
            break
        checked = evidence[task]
        if checked is None:
            update(task, "blocked", "未能取得可核实的结果。")
        elif task == "purchase" and not checked:
            update(task, "blocked", "没有找到匹配的订单商品。")
        elif task == "purchase" and len(checked) > 1:
            update(task, "waiting", "有多件匹配商品，请回复要处理的订单号和 SKU。")
        elif isinstance(checked, dict):
            update(task, "completed" if checked["decision"] == "eligible" else "blocked", checked["message"])
        else:
            update(task, "completed", "未找到符合条件的在售商品。" if not checked else None)
        if task == "purchase" and checked and len(checked) == 1:
            evidence["item"] = checked[0]
        next_tasks = replan(task, goal, evidence)
        if task == "exchange_eligibility" and "return_eligibility" in next_tasks:
            update("return_eligibility", "pending", f"{checked['message']}按你的要求，继续核对退货资格。")
        queue[:0] = next_tasks
    for task, step in list(plan_steps.items()):
        if step["status"] != "pending":
            continue
        exchange = evidence.get("exchange_eligibility") or {}
        if limited:
            detail = "本轮查询已达到执行预算。"
        elif not evidence.get("item"):
            detail = "需要先定位具体订单商品。"
        elif task == "return_eligibility" and exchange.get("decision") == "eligible":
            detail = "换货初步条件已满足，无需核对退货资格。"
        else:
            detail = "换货条件尚未核实，暂不转入退货分支。"
        update(task, "skipped", detail)
    return evidence, {"mode": "dynamic", "executed": executed, "limited": limited,
                      "plan_steps": list(plan_steps.values()),
                      "steps": steps, "max_steps": MAX_STEPS, "max_tool_calls": MAX_TOOL_CALLS,
                      "time_budget_seconds": TIME_BUDGET_SECONDS, "model_cost_cents": 0}

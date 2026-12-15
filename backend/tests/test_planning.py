from datetime import UTC, datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.conversation_graph import planning
from app.models import Order, Product
from test_foundation import change, chat_turn, client, login


QUESTION = "我上周买的耳机右耳没声音了，如果能换货就帮我换，不能换的话看看能不能退，另外推荐一款质量更好的，贵一点也可以。"


@pytest.mark.parametrize("can_exchange", [True, False])
def test_conditional_after_sale_replans_and_waits_for_confirmation(client, can_exchange):
    engine = client.application.extensions["db_engine"]
    now = datetime.now(timezone(timedelta(hours=8)))
    last_week = now.replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday() + 4)
    with Session(engine) as db, db.begin():
        order = db.scalar(select(Order).where(Order.order_no == "ORD003"))
        order.placed_at = last_week.astimezone(UTC)
        item = order.items[0]
        item.category_snapshot = "耳机"
        item.unit_price_cents = 1000
        if not can_exchange:
            db.get(Product, item.product_id).stock_qty = 0
        for other in order.items[1:]:
            other.category_snapshot = "配件"
    login(client, "customer2")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, chat, QUESTION)
    trace = answer["payload"]["trace"]
    assert trace["planning"]["mode"] == "dynamic"
    assert ("return_eligibility" in trace["planning"]["executed"]) is not can_exchange
    confirmation = "确认换货" if can_exchange else "确认退货"
    assert confirmation in answer["text"]
    steps = {step["key"]: step for step in trace["planning"]["plan_steps"]}
    assert steps["purchase"]["status"] == "completed"
    assert steps["confirmation"]["status"] == "waiting"
    assert confirmation in steps["confirmation"]["detail"]
    if not can_exchange:
        assert steps["exchange_eligibility"]["status"] == "blocked"
        assert steps["return_eligibility"]["status"] == "completed"
        assert "同款商品当前不可供应" in steps["return_eligibility"]["detail"]
    else:
        assert steps["return_eligibility"]["status"] == "skipped"
    stream = client.get(f"/api/v1/conversations/{chat}/turns/{answer['turn_id']}/events").get_data(as_text=True)
    updates = [json.loads(line[6:])["planning"] for line in stream.splitlines()
               if line.startswith("data: ") and '"planning":' in line]
    assert any(step["key"] == "purchase" and step["status"] == "running"
               for update in updates for step in update["plan_steps"])
    assert any(block["type"] == "product" for block in answer["payload"]["blocks"])
    assert client.get("/api/v1/tickets").json["items"] == []
    result = chat_turn(client, chat, confirmation)
    assert result["payload"]["trace"]["planning"]["plan_steps"][-1]["status"] == "completed"
    ticket = next(block for block in result["payload"]["blocks"] if block["type"] == "ticket")
    case = client.get(f"/api/v1/tickets/{ticket['ticket_no']}").json["return_case"]
    assert case["service_kind"] == ("exchange" if can_exchange else "return")
    chat_turn(client, chat, confirmation)
    assert len(client.get("/api/v1/tickets").json["items"]) == 1


def test_changed_stock_invalidates_confirmation(client):
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        order = db.scalar(select(Order).where(Order.order_no == "ORD003"))
        for item in order.items:
            item.category_snapshot = "键盘"
        item = order.items[0]
        item.category_snapshot = "耳机"
        product_id = item.product_id
        product = db.get(Product, product_id)
        product.stock_qty = 2
        product.status = "active"
    login(client, "customer2")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, chat, QUESTION.replace("上周", "之前"))
    assert "确认换货" in answer["text"]
    with Session(engine) as db, db.begin():
        db.get(Product, product_id).stock_qty = 0
    result = chat_turn(client, chat, "确认换货")
    assert "售后条件已变化" in result["text"]
    assert result["payload"]["trace"]["planning"]["plan_steps"][-1]["status"] == "blocked"
    assert client.get("/api/v1/tickets").json["items"] == []


def test_planner_stops_when_time_budget_is_spent(client, monkeypatch):
    clock = iter([0.0, 1.0, 6.0])
    monkeypatch.setattr(planning, "monotonic", lambda: next(clock))
    monkeypatch.setattr(planning, "execute_task", lambda *_: [])
    goal = planning.planner(QUESTION, {}, ["耳机"])
    with client.application.app_context():
        _, trace = planning.run_plan(goal, None)
    assert trace["limited"] is True
    assert trace["executed"] == ["purchase"]
    assert trace["model_cost_cents"] == 0
    assert {step["key"]: step["status"] for step in trace["plan_steps"]}["purchase"] == "blocked"

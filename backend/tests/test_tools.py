from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models import ChatTurn, Conversation, Order, Ticket, ToolCall, User
from app.tools import ReadCircuit, ToolError, invoke_write_tool, read_tool, write_ticket_tool
from test_foundation import change, chat_turn, client, login


def test_registered_tools_validate_scope_and_audit(client):
    engine = client.application.extensions["db_engine"]
    with client.application.app_context(), Session(engine) as db:
        owner = db.scalar(select(User).where(User.login_name == "customer1"))
        with pytest.raises(ToolError, match="参数"):
            read_tool("query_logistics", owner.id, {"order_no": "ORD001", "customer_id": str(owner.id)})
        assert read_tool("query_logistics", owner.id, {"order_no": "ORD003"}) is None
        with pytest.raises(ToolError, match="事务"):
            read_tool("cancel_order", owner.id, {"order_no": "ORD001"})
        result = read_tool("query_logistics", owner.id, {"order_no": "ORD001"})
        assert result["order_no"] == "ORD001"
        audits = db.scalars(select(ToolCall).where(ToolCall.actor_id == owner.id)).all()
        assert {row.status for row in audits} >= {"rejected", "not_found", "completed"}
        assert all(row.elapsed_ms >= 0 and row.cost_cents == 0 for row in audits)


def test_chat_uses_registered_read_and_transactional_write_tools(client):
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    chat_turn(client, chat, "查 ORD001 物流")
    chat_turn(client, chat, "请转人工客服")
    assert client.get("/api/v1/admin/tools/audit").status_code == 403
    login(client, "admin")
    registered = client.get("/api/v1/admin/tools")
    assert registered.status_code == 200
    high_risk = next(row for row in registered.json["items"] if row["name"] == "cancel_order")
    assert high_risk["enabled"] is True and high_risk["confirmation_required"] is True
    assert client.get("/api/v1/admin/tools/audit").status_code == 200
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db:
        rows = db.scalars(select(ToolCall).where(ToolCall.status == "completed")).all()
        assert any(row.tool_name == "query_logistics" for row in rows)
        assert any(row.tool_name == "create_support_ticket" and row.idempotency_key for row in rows)


def test_write_requires_confirmation_and_replays_the_same_ticket(client):
    from test_foundation import return_order_skus

    login(client, "customer2")
    sku = return_order_skus(client)[0]
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    turn_id = change(client, "POST", f"/conversations/{chat}/turns", {
        "client_message_id": str(uuid4()), "text": f"我要退货 ORD003 {sku}",
    }).json["turn_id"]
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, UUID(chat))
        turn = db.get(ChatTurn, UUID(turn_id))
        data = {"kind": "after_sale", "order_no": "ORD003", "item_sku": sku, "summary": "退货申请"}
        with pytest.raises(ToolError, match="确认"):
            write_ticket_tool(db, conversation, turn, data)
        first, created = write_ticket_tool(db, conversation, turn, data, confirmed=True)
        second, replay_created = write_ticket_tool(db, conversation, turn, data, confirmed=True)
        assert created and not replay_created and first.id == second.id
        with pytest.raises(ToolError, match="不同"):
            write_ticket_tool(db, conversation, turn, {**data, "summary": "其他说明"}, confirmed=True)
        assert db.scalar(select(func.count(Ticket.id))) == 1


def test_read_circuit_reopens_after_single_successful_probe(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr("app.tools.monotonic", lambda: clock[0])
    breaker = ReadCircuit()
    for _ in range(3):
        breaker.enter("query_logistics")
        breaker.finish("query_logistics", failed=True)
    with pytest.raises(ToolError, match="暂时不可用"):
        breaker.enter("query_logistics")
    clock[0] = 31
    breaker.enter("query_logistics")
    with pytest.raises(ToolError, match="暂时不可用"):
        breaker.enter("query_logistics")
    breaker.finish("query_logistics", failed=False)
    breaker.enter("query_logistics")


def test_read_retry_keeps_a_single_audit_with_attempt_count(client, monkeypatch):
    from app import tools

    engine = client.application.extensions["db_engine"]
    original = tools.get_tracking
    calls = 0

    def flaky(actor, order):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OperationalError("lookup", {}, OSError("temporary disconnect"))
        return original(actor, order)

    monkeypatch.setattr(tools, "get_tracking", flaky)
    with client.application.app_context(), Session(engine) as db:
        actor = db.scalar(select(User.id).where(User.login_name == "customer1"))
        assert read_tool("query_logistics", actor, {"order_no": "ORD001"})
        audit = db.scalar(select(ToolCall).where(ToolCall.actor_id == actor))
        assert audit.status == "completed" and audit.attempts == calls == 2


def open_chat(client, account, text):
    login(client, account)
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    turn_id = change(client, "POST", f"/conversations/{chat}/turns", {
        "client_message_id": str(uuid4()), "text": text}).json["turn_id"]
    return chat, turn_id


def test_cancel_order_requires_confirmation_ownership_and_replays(client):
    chat, turn_id = open_chat(client, "customer1", "取消订单 ORD002")
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, UUID(chat))
        turn = db.get(ChatTurn, UUID(turn_id))
        with pytest.raises(ToolError, match="确认"):
            invoke_write_tool("cancel_order", db, conversation, turn, {"order_no": "ORD002"})
        with pytest.raises(ToolError, match="未找到"):
            invoke_write_tool("cancel_order", db, conversation, turn, {"order_no": "ORD003"}, confirmed=True)
        first = invoke_write_tool("cancel_order", db, conversation, turn, {"order_no": "ORD002"}, confirmed=True)
        assert first.status == "cancelled" and first.cancelled
        assert db.scalar(select(Order.status).where(Order.order_no == "ORD002")) == "cancelled"
        replay = invoke_write_tool("cancel_order", db, conversation, turn, {"order_no": "ORD002"}, confirmed=True)
        assert replay.status == "cancelled"
        with pytest.raises(ToolError, match="不同"):
            invoke_write_tool("cancel_order", db, conversation, turn,
                              {"order_no": "ORD002", "reason": "改主意"}, confirmed=True)
        statuses = set(db.scalars(select(ToolCall.status).where(ToolCall.tool_name == "cancel_order")))
        assert {"completed", "replayed", "rejected", "not_found"} <= statuses


def test_modify_shipping_address_checks_state_and_confirmation(client):
    chat, turn_id = open_chat(client, "customer1", "改一下收货地址")
    engine = client.application.extensions["db_engine"]
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, UUID(chat))
        turn = db.get(ChatTurn, UUID(turn_id))
        with pytest.raises(ToolError, match="发货"):
            invoke_write_tool("modify_shipping_address", db, conversation, turn,
                              {"order_no": "ORD001", "address": "广东省深圳市南山区科技园 1 号"}, confirmed=True)
    chat, turn_id = open_chat(client, "customer1", "改 ORD002 的地址")
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, UUID(chat))
        turn = db.get(ChatTurn, UUID(turn_id))
        address = "广东省深圳市南山区科技园 1 号"
        result = invoke_write_tool("modify_shipping_address", db, conversation, turn,
                                   {"order_no": "ORD002", "address": address}, confirmed=True)
        assert result.address == address
        assert db.scalar(select(Order.shipping_address).where(Order.order_no == "ORD002")) == address


def test_request_refund_opens_one_after_sale_case(client):
    from test_foundation import return_order_skus

    login(client, "customer2")
    sku = return_order_skus(client)[0]
    chat, turn_id = open_chat(client, "customer2", f"退款 ORD003 {sku}")
    engine = client.application.extensions["db_engine"]
    payload = {"order_no": "ORD003", "item_sku": sku, "reason": "不想要了"}
    with Session(engine) as db, db.begin():
        conversation = db.get(Conversation, UUID(chat))
        turn = db.get(ChatTurn, UUID(turn_id))
        with pytest.raises(ToolError, match="确认"):
            invoke_write_tool("request_refund", db, conversation, turn, payload)
        first = invoke_write_tool("request_refund", db, conversation, turn, payload, confirmed=True)
        assert first.created and first.ticket_no.startswith("TK")
        replay = invoke_write_tool("request_refund", db, conversation, turn, payload, confirmed=True)
        assert (replay.ticket_no, replay.created) == (first.ticket_no, False)
        assert db.scalar(select(func.count(Ticket.id))) == 1


def test_chat_cancels_order_only_after_exact_confirmation(client):
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    preview = chat_turn(client, chat, "帮我取消 ORD002")
    assert "确认取消" in preview["text"]
    assert all(item["type"] != "action" for item in preview["payload"]["blocks"])
    answer = chat_turn(client, chat, "确认取消")
    block = next(item for item in answer["payload"]["blocks"] if item["type"] == "action")
    assert block["action"] == "cancel_order" and block["order_no"] == "ORD002"
    assert answer["payload"]["trace"]["action"] == "cancel_order"
    orders = client.get("/api/v1/customer/orders").json["items"]
    assert next(row for row in orders if row["order_no"] == "ORD002")["status"] == "cancelled"


def test_chat_collects_address_and_requires_confirmation(client):
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    preview = chat_turn(client, chat, "我要修改收货地址 ORD002")
    assert "收货地址" in preview["text"]
    preview = chat_turn(client, chat, "广东省深圳市南山区科技园 1 号")
    assert "确认修改" in preview["text"]
    answer = chat_turn(client, chat, "确认修改")
    block = next(item for item in answer["payload"]["blocks"] if item["type"] == "action")
    assert block["action"] == "modify_shipping_address"
    assert block["address"] == "广东省深圳市南山区科技园 1 号"
    assert answer["payload"]["trace"]["action"] == "modify_shipping_address"


def test_chat_refund_creates_ticket_after_confirmation(client):
    from test_foundation import return_order_skus

    login(client, "customer2")
    sku = return_order_skus(client)[0]
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    preview = chat_turn(client, chat, f"帮我给 ORD003 的 {sku} 申请退款")
    assert "确认退款" in preview["text"]
    answer = chat_turn(client, chat, "确认退款")
    block = next(item for item in answer["payload"]["blocks"] if item["type"] == "action")
    assert block["action"] == "request_refund" and block["ticket_no"].startswith("TK")
    assert answer["payload"]["trace"]["ticket_no"] == block["ticket_no"]


def test_tool_metrics_expose_latency_and_success_rate(client):
    engine = client.application.extensions["db_engine"]
    with client.application.app_context(), Session(engine) as db:
        actor = db.scalar(select(User.id).where(User.login_name == "customer1"))
        read_tool("query_logistics", actor, {"order_no": "ORD001"})
        read_tool("query_logistics", actor, {"order_no": "ORD999"})
    login(client, "admin")
    data = client.get("/api/v1/admin/tools/metrics").json
    assert data["window"] >= 2
    item = next(row for row in data["items"] if row["tool"] == "query_logistics")
    assert item["calls"] == 2 and item["completed"] == 1 and item["not_found"] == 1
    assert item["success_rate"] == 0.5
    assert item["p95_elapsed_ms"] >= item["avg_elapsed_ms"] >= 0
    assert data["total"]["calls"] >= 2

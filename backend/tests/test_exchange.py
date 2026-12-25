from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from app.chat.worker import process_one
from app.conversation_graph.graph import build_graph
from app.conversation_graph.router import resolve_route
from test_foundation import change, client, login


def test_router_does_not_bind_the_logistics_order_to_exchange():
    plan = resolve_route("耳机到了但右耳没声，我想换货，顺便查另一单 ORD004", {}, ["耳机"])
    assert plan["tracking"] and plan["orders"] == ["ORD004"]
    assert plan["exchange"]["order_no"] is None
    assert plan["exchange"]["category"] == "耳机"
    plan = resolve_route("我想换货 ORD003 HEADSET_Z2 并查 ORD004", {}, ["耳机"])
    assert plan["orders"] == ["ORD004"]
    assert (plan["exchange"]["order_no"], plan["exchange"]["sku"]) == ("ORD003", "HEADSET_Z2")
    assert resolve_route("如果耳机有问题，我想换货", {}, ["耳机"])["exchange"] is None
    assert resolve_route("先别帮我换货 ORD003 QJ-002", {}, ["耳机"])["exchange"] is None


def test_exchange_survives_model_timeout_new_chat_and_staff_reassignment(client):
    def timeout(*_):
        raise TimeoutError("classifier unavailable")

    graph = build_graph(InMemorySaver(), classify=timeout)
    login(client, "customer2")

    def new_chat():
        return change(client, "POST", "/conversations", {}).json["conversation_id"]

    def say(chat, question):
        posted = change(client, "POST", f"/conversations/{chat}/turns", {
            "client_message_id": str(uuid4()), "text": question,
        })
        assert posted.status_code == 202, posted.json
        assert process_one(client.application, graph)
        route = f"/api/v1/conversations/{chat}"
        messages = client.get(f"{route}/messages").json["items"]
        return messages[-1], client.get(f"{route}/turns/{posted.json['turn_id']}/events").get_data(as_text=True)

    first = new_chat()
    reply, events = say(first, "耳机到了但右耳没声，我想换货，顺便查另一单")
    assert "换货商品" in reply["text"] and "要查物流的订单号" in reply["text"]
    assert '"router": "fallback"' in events
    reply, events = say(first, "ORD004")
    assert any(block["type"] == "tracking" and block["order_no"] == "ORD004" for block in reply["payload"]["blocks"])
    assert not any(block["type"] == "ticket" for block in reply["payload"]["blocks"])
    assert '"router": "rules"' in events  # An unambiguous slot answer bypasses classification.

    orders = client.get("/api/v1/customer/orders").json["items"]
    sku = next(order for order in orders if order["order_no"] == "ORD003")["items"][0]["sku"]
    reply, events = say(first, f"ORD003 {sku}，顺便查 ORD004 的物流")
    blocks = reply["payload"]["blocks"]
    assert blocks[0]["order_no"] == "ORD004"
    ticket = next(block["ticket_no"] for block in blocks if block["type"] == "ticket")
    assert '"preview":' in events
    customer_path = f"/api/v1/tickets/{ticket}"
    original = client.get(customer_path).json["return_case"]
    assert original["service_kind"] == "exchange"

    second = new_chat()
    resumed, _ = say(second, "继续上次换货")
    assert resumed["payload"]["blocks"][0]["ticket_no"] == ticket
    duplicate, _ = say(second, f"我要换货 ORD003 {sku}")
    assert duplicate["payload"]["blocks"][0]["ticket_no"] == ticket
    login(client, "customer1")
    denied, _ = say(new_chat(), f"{ticket} 换货进度")
    assert not denied["payload"]["blocks"]

    staff_path = f"/staff/tickets/{ticket}"
    login(client, "admin")
    roster = client.get("/api/v1/staff/ticket-assignees").json["items"]
    assert len(roster) >= 2
    for assignee in roster[:2]:
        detail = client.get("/api/v1" + staff_path).json
        result = change(client, "POST", staff_path + "/actions", {
            "action": "assign", "expected_version": detail["version"], "assignee_id": assignee["id"],
        })
        assert result.status_code == 200, result.json
        assert result.json["return_case"]["id"] == original["id"]
    login(client, "staff1")
    stale = change(client, "POST", staff_path + "/return-actions", {
        "action": "approve_return", "request_id": str(uuid4()), "expected_version": original["version"],
    })
    assert stale.status_code == 404
    login(client, "staff2")

    def advance(action, **fields):
        case = client.get("/api/v1" + staff_path).json["return_case"]
        response = change(client, "POST", staff_path + "/return-actions", {
            "action": action, "request_id": str(uuid4()), "expected_version": case["version"], **fields,
        })
        assert response.status_code == 200, response.json
        assert response.json["id"] == original["id"]
        return response.json

    approved = advance("approve_return")
    login(client, "customer2")
    shipped = change(client, "POST", f"/tickets/{ticket}/return-shipment", {
        "expected_version": approved["version"], "request_id": str(uuid4()), "tracking_no": "RETURN123",
    })
    assert shipped.status_code == 200
    login(client, "staff2")
    advance("accept_inspection")
    assert advance("ship_replacement", tracking_no="NEW12345")["status"] == "replacement_shipped"
    assert advance("complete_exchange")["status"] == "exchanged"
    login(client, "customer2")
    result, _ = say(second, "查换货进度")
    assert "换货已完成" in result["text"] and "NEW12345" in result["text"]

import pytest
from flask import Flask
from uuid import UUID, uuid4


@pytest.fixture
def client(tmp_path):
    import app

    factory = getattr(app, "create_app", None)
    assert factory is not None, "The Flask application factory is missing"
    from app.db import Base

    application = factory({
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        "SECRET_KEY": "test-key",
        "TESTING": True,
        "DEMO_PASSWORD": "DemoShop!2026",
        "CHAT_MODEL": None,
        "CHAT_MODEL_API_KEY": None,
        "VISION_MODEL": None,
    })
    assert isinstance(application, Flask)
    Base.metadata.create_all(application.extensions["db_engine"])
    runner = application.test_cli_runner()
    for _ in range(2):
        result = runner.invoke(args=["seed-demo"])
        assert result.exit_code == 0, result.output
    with application.test_client() as test_client:
        yield test_client
    application.extensions["db_engine"].dispose()


def login(client, name, password="DemoShop!2026"):
    token = client.get("/api/v1/auth/csrf").json["csrf_token"]
    return client.post(
        "/api/v1/auth/login",
        json={"login_name": name, "password": password},
        headers={"X-CSRF-Token": token},
    )


@pytest.mark.parametrize("name, role, entry", [
    ("customer1", "customer", "/customer/orders"),
    ("staff1", "staff", "/staff/workspace"),
    ("admin", "admin", "/admin/products"),
])
def test_role_sign_in_and_logout(client, name, role, entry):
    assert client.get(f"/api/v1{entry}").status_code == 401
    signed_in = login(client, name)
    assert signed_in.status_code == 200
    assert signed_in.json["user"]["role"] == role
    assert "HttpOnly" in signed_in.headers["Set-Cookie"]
    assert client.get("/api/v1/auth/me").json["user"]["role"] == role
    assert client.get(f"/api/v1{entry}").status_code == 200
    assert client.post("/api/v1/auth/logout", headers={
        "X-CSRF-Token": signed_in.json["csrf_token"],
    }).status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_csrf_credentials_and_cross_role_permissions(client):
    assert client.post("/api/v1/auth/login", json={}).status_code == 403
    assert login(client, "customer1", "incorrect").status_code == 401
    assert login(client, "customer1").status_code == 200
    assert client.get("/api/v1/admin/products").status_code == 403
    assert client.get("/api/v1/staff/workspace").status_code == 403
    assert client.post("/api/v1/auth/logout").status_code == 403
    assert login(client, "staff1").status_code == 200
    assert client.get("/api/v1/admin/orders").status_code == 403
    assert login(client, "admin").status_code == 200
    assert client.get("/api/v1/staff/workspace").status_code == 200


def test_simulated_tracking_requires_order_ownership(client):
    assert login(client, "customer1").status_code == 200
    rows = client.get("/api/v1/customer/orders").json["items"]
    assert len(rows) == 2
    tracking = client.get("/api/v1/customer/orders/ORD001/tracking")
    assert tracking.json["shipment"]["source"] == "simulated"
    assert tracking.json["shipment"]["status"] == "in_transit"
    unshipped = client.get("/api/v1/customer/orders/ORD002/tracking")
    assert unshipped.json["shipment"] is None
    other = client.get("/api/v1/customer/orders/ORD003/tracking")
    missing = client.get("/api/v1/customer/orders/ORD999/tracking")
    assert other.status_code == missing.status_code == 404
    assert other.json["error"] == missing.json["error"]


def change(client, method, path, payload=None):
    token = client.get("/api/v1/auth/csrf").json["csrf_token"]
    return client.open(f"/api/v1{path}", method=method, json=payload, headers={"X-CSRF-Token": token})


def test_catalog_changes_are_visible_to_customers(client):
    login(client, "admin")
    data = {"sku": "QJ-W102", "name": "月白运动手表", "category": "手表", "price_cents": 25900, "stock_qty": 8}
    created = change(client, "POST", "/admin/products", data)
    assert created.status_code == 201, created.json
    assert change(client, "POST", "/admin/products", data).status_code == 409
    product_id = created.json["id"]
    assert change(client, "PATCH", f"/admin/products/{product_id}", {"price_cents": 23900}).status_code == 200
    login(client, "customer1")
    results = client.get("/api/v1/customer/products?q=月白").json["items"]
    assert [item["price_cents"] for item in results] == [23900]
    assert change(client, "PATCH", f"/admin/products/{product_id}", {"stock_qty": 0}).status_code == 403
    login(client, "admin")
    assert change(client, "PATCH", f"/admin/products/{product_id}", {"status": "inactive"}).status_code == 200
    login(client, "customer1")
    assert client.get("/api/v1/customer/products?q=月白").json["items"] == []


def test_order_creation_and_shipping_preserve_snapshot_and_ownership(client):
    login(client, "admin")
    catalog = client.get("/api/v1/admin/products?status=active").json["items"]
    buyer = client.get("/api/v1/admin/customers?q=customer1").json["items"][0]
    sku = catalog[0]
    created = change(client, "POST", "/admin/orders", {
        "customer_id": buyer["id"], "items": [{"product_id": sku["id"], "quantity": 2}],
    })
    assert created.status_code == 201, created.json
    order = created.json
    assert order["total_cents"] == sku["price_cents"] * 2
    order_path = f"/admin/orders/{order['id']}"
    assert change(client, "PATCH", f"/admin/products/{sku['id']}", {"price_cents": 100}).status_code == 200
    shipment = {"carrier": "云途快运", "tracking_no": "YT110825", "status": "in_transit", "last_location": "佛山配送站"}
    assert change(client, "PUT", f"{order_path}/shipment", shipment).status_code == 200
    assert change(client, "PATCH", order_path, {"status": "cancelled"}).status_code == 409
    assert client.get(f"/api/v1{order_path}").json["total_cents"] == order["total_cents"]
    tracking = f"/api/v1/customer/orders/{order['order_no']}/tracking"
    login(client, "customer1")
    result = client.get(tracking).json
    assert result["status"] == "shipped"
    assert result["shipment"]["tracking_no"] == shipment["tracking_no"]
    login(client, "customer2")
    assert client.get(tracking).status_code == 404


def test_publish_replaces_live_version_and_keeps_immutable_history(client):
    login(client, "admin")
    article = change(client, "POST", "/admin/kb/articles", {"article_key": "year-end", "topic": "promotion"})
    assert article.status_code == 201, article.json
    path = f"/admin/kb/articles/{article.json['id']}/versions"
    first = change(client, "POST", path, {"title": "年末活动", "body": "会员积分双倍。", "aliases": ["会员活动"]})
    assert first.status_code == 201, first.json
    first_path = f"{path}/{first.json['id']}"
    login(client, "customer1")
    assert client.get("/api/v1/customer/faq?q=会员活动").json["items"] == []
    assert change(client, "POST", f"{first_path}/publish").status_code == 403
    login(client, "admin")
    assert change(client, "POST", f"{first_path}/publish").status_code == 200
    assert change(client, "PATCH", first_path, {"body": "覆盖正文"}).status_code == 409
    second = change(client, "POST", path, {"title": "年末活动", "body": "会员积分三倍。", "aliases": ["会员活动"]})
    second_path = f"{path}/{second.json['id']}"
    assert change(client, "POST", f"{second_path}/publish").status_code == 200
    assert change(client, "POST", f"{first_path}/publish").status_code == 409
    versions = client.get(f"/api/v1{path}").json["items"]
    assert versions[1]["effective_to"] == versions[0]["effective_from"]
    login(client, "customer1")
    results = client.get("/api/v1/customer/faq?q=会员活动").json["items"]
    assert [(entry["version_no"], entry["body"]) for entry in results] == [(2, "会员积分三倍。")]


def test_seed_keeps_expired_promotion_out_of_current_answers(client):
    login(client, "customer1")
    assert client.get("/api/v1/customer/faq?q=年货节").json["items"] == []
    assert client.get("/api/v1/customer/faq?q=过期优惠").json["items"] == []
    current = client.get("/api/v1/customer/faq?q=满减").json["items"]
    assert [entry["article_key"] for entry in current] == ["member-offer"]


def chat_turn(client, conversation, text, client_message_id=None):
    prefix = f"/conversations/{conversation}"
    result = change(client, "POST", prefix + "/turns", {
        "client_message_id": client_message_id or str(uuid4()), "text": text,
    })
    assert result.status_code == 202, result.json
    executed = client.application.test_cli_runner().invoke(args=["run-worker", "--once"])
    assert executed.exit_code == 0, executed.output
    turn = client.get(f"/api/v1{prefix}/turns/{result.json['turn_id']}").json
    assert turn["status"] == "completed", turn
    items = client.get(f"/api/v1{prefix}/messages").json["items"]
    assert items[-1]["id"] == turn["assistant_message_id"]
    return items[-1]


def test_chat_recovers_missing_order_while_answering_other_intents(client):
    login(client, "customer1")
    created = change(client, "POST", "/conversations")
    assert created.status_code == 201
    conversation = created.json["conversation_id"]
    reply = chat_turn(client, conversation, "推荐一款500元以内的手表，顺便查一下物流，有什么优惠？")
    assert "订单号" in reply["text"]
    products = [block for block in reply["payload"]["blocks"] if block["type"] == "product"]
    assert products and all(block["price_cents"] <= 50000 for block in products)
    assert reply["payload"]["citations"][0]["article_key"] == "member-offer"
    trace = reply["payload"]["trace"]
    assert trace["intents"] == ["product", "order_tracking", "faq"]
    assert trace["router"] in {"rules", "model", "fallback"}
    assert {"product", "faq"} <= {node["node"] for node in trace["nodes"]}
    assert trace["elapsed_ms"] >= 0 and all(node["elapsed_ms"] >= 0 for node in trace["nodes"])
    tracking = chat_turn(client, conversation, "ORD001")
    assert tracking["payload"]["blocks"][0]["order_no"] == "ORD001"
    assert tracking["payload"]["blocks"][0]["status"] == "in_transit"
    assert tracking["payload"]["blocks"][0]["source"] == "simulated"
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import Conversation
    with Session(client.application.extensions["db_engine"]) as db:
        stored = db.scalar(select(Conversation.context_json).where(Conversation.id == UUID(conversation)))
    assert stored["active_order_id"]
    follow_up = chat_turn(client, conversation, "这单能退吗？")
    assert "当前订单状态" in follow_up["text"]
    assert any(citation["article_key"] == "return-policy" for citation in follow_up["payload"]["citations"])


def test_chat_turn_deduplication_and_visibility(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    prefix = f"/conversations/{conversation}"
    data = {"client_message_id": str(uuid4()), "text": "帮我查 ORD003 的物流"}
    turn = change(client, "POST", prefix + "/turns", data)
    assert turn.status_code == 202
    replay = change(client, "POST", prefix + "/turns", data)
    assert replay.status_code == 200 and replay.json["turn_id"] == turn.json["turn_id"]
    assert change(client, "POST", prefix + "/turns", {**data, "text": "已修改"}).json["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    queued = change(client, "POST", prefix + "/turns", {**data, "client_message_id": str(uuid4())})
    assert queued.json["error"]["code"] == "TURN_IN_PROGRESS"
    executed = client.application.test_cli_runner().invoke(args=["run-worker", "--once"])
    assert executed.exit_code == 0, executed.output
    answer = client.get(f"/api/v1{prefix}/messages").json["items"]
    assert len(answer) == 2
    assert not answer[1]["payload"]["blocks"]
    assert "没有查到" in answer[1]["text"]
    login(client, "customer2")
    assert client.get(f"/api/v1{prefix}/messages").status_code == 404
    assert client.get(f"/api/v1{prefix}/turns/{turn.json['turn_id']}").status_code == 404


def test_chat_lease_prevents_an_expired_worker_from_appending_a_reply(client):
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.orm import Session
    from app.chat.worker import claim_one, finalize
    from app.models import ChatTurn

    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    prefix = f"/conversations/{conversation}"
    assert change(client, "POST", prefix + "/turns", {"client_message_id": str(uuid4()), "text": "ORD001"}).status_code == 202
    engine = client.application.extensions["db_engine"]
    old = claim_one(engine)
    with Session(engine) as db, db.begin():
        db.get(ChatTurn, old.turn_id).lease_until = datetime.now(UTC) - timedelta(seconds=2)
    replacement = claim_one(engine)
    assert replacement.turn_id == old.turn_id and replacement.attempt_no == 2
    answer = {"answer": "物流查询结束。", "payload": {"blocks": [], "citations": []}, "context": {}}
    assert not finalize(engine, old, answer=answer)
    assert finalize(engine, replacement, answer=answer)
    assert not finalize(engine, replacement, answer=answer)
    assert [row["role"] for row in client.get(f"/api/v1{prefix}/messages").json["items"]] == ["customer", "assistant"]


def test_explicit_return_reuses_a_ticket_and_other_questions_stay_read_only(client):
    login(client, "customer2")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    for text in ("ORD003 能退吗？", "请问 ORD003 能不能退货？", "如果 ORD003 有问题我想退货，先查一下物流。", "先不要转人工。"):
        answer = chat_turn(client, conversation, text)
        assert all(item["type"] != "ticket" for item in answer["payload"]["blocks"])
    rejected = chat_turn(client, conversation, "帮我给 ORD004 申请退货")
    assert "转人工" in rejected["text"] and not rejected["payload"]["blocks"]
    answer = chat_turn(client, conversation, "我要申请退货")
    assert "订单号" in answer["text"] and not answer["payload"]["blocks"]
    number_message_id = str(uuid4())
    answer = chat_turn(client, conversation, "单号是 ORD003", number_message_id)
    ticket = next(block for block in answer["payload"]["blocks"] if block["type"] == "ticket")
    assert ticket["kind"] == "after_sale" and ticket["status"] == "pending"
    assert answer["payload"]["trace"]["action"] == "after_sale"
    assert answer["payload"]["trace"]["ticket_no"] == ticket["ticket_no"]
    same_request = change(client, "POST", f"/conversations/{conversation}/turns", {
        "client_message_id": number_message_id, "text": "单号是 ORD003",
    })
    assert same_request.status_code == 200 and same_request.json["assistant_message_id"] == answer["id"]
    repeated = chat_turn(client, conversation, "可以帮我给 ORD003 申请退货吗？")
    assert repeated["payload"]["blocks"][-1]["ticket_no"] == ticket["ticket_no"]
    assert len(client.get("/api/v1/tickets").json["items"]) == 1


def test_confirmation_is_bound_to_the_last_prompt(client):
    login(client, "customer2")
    identifier = change(client, "POST", "/conversations").json["conversation_id"]
    question = "如果 ORD003 符合条件，我想退货。"
    prompt = chat_turn(client, identifier, question)
    assert "请回复「确认」" in prompt["text"]
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import Conversation
    with Session(client.application.extensions["db_engine"]) as db:
        pending = db.scalar(select(Conversation.context_json).where(Conversation.id == UUID(identifier)))["pending"]
    assert pending["kind"] == "return_request" and pending["confirm"] is True and pending["order_id"]
    chat_turn(client, identifier, "有什么优惠？")
    assert not chat_turn(client, identifier, "确认")["payload"]["blocks"]
    chat_turn(client, identifier, question)
    reply = chat_turn(client, identifier, "确认")
    assert any(block["type"] == "ticket" for block in reply["payload"]["blocks"])
    assert not chat_turn(client, identifier, "确认")["payload"]["blocks"]
    from app.chat.worker import claim_one, load_input

    posted = change(client, "POST", f"/conversations/{identifier}/turns",
                    {"client_message_id": str(uuid4()), "text": "这次的新问题"})
    assert posted.status_code == 202
    engine = client.application.extensions["db_engine"]
    _, state = load_input(engine, claim_one(engine))
    assert len(state["recent_messages"]) == 8
    assert state["recent_messages"][-1]["role"] == "assistant"
    assert all(row["text"] != "这次的新问题" for row in state["recent_messages"])


def test_handoff_claim_reply_resolve_and_customer_message_idempotency(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, conversation, "请帮我转人工客服")
    ticket = answer["payload"]["blocks"][-1]
    assert ticket["kind"] == "general"
    number = ticket["ticket_no"]
    assert chat_turn(client, conversation, "转人工")['payload']['blocks'][-1]['ticket_no'] == number
    login(client, "customer2")
    assert client.get(f"/api/v1/tickets/{number}").status_code == 404

    path = f"/staff/tickets/{number}"
    login(client, "staff1")
    pending = client.get(f"/api/v1{path}").json
    assert pending["status"] == "pending" and pending["messages"] == []
    response = change(client, "POST", path + "/actions", {"action": "claim", "expected_version": pending["version"]})
    assert response.status_code == 200
    assert response.json["status"] == "in_progress"
    login(client, "staff2")
    assert change(client, "POST", path + "/actions", {"action": "claim", "expected_version": pending["version"]}).status_code == 409
    assert client.get(f"/api/v1{path}").status_code == 404

    login(client, "staff1")
    reply = {"request_id": str(uuid4()), "text": "我已收到你的问题，请补充商品情况。"}
    posted = change(client, "POST", path + "/replies", reply)
    assert posted.status_code == 201
    replay = change(client, "POST", path + "/replies", reply)
    assert replay.status_code == 200 and replay.json["message_id"] == posted.json["message_id"]
    assert change(client, "POST", path + "/replies", {**reply, "text": "另一个内容"}).status_code == 409

    login(client, "customer1")
    extra = {"request_id": str(uuid4()), "text": "外包装完整，商品也已拍照留存。"}
    assert change(client, "POST", f"/tickets/{number}/replies", extra).status_code == 201
    login(client, "staff1")
    detail = client.get(f"/api/v1{path}").json
    assert any(message["text"] == extra["text"] for message in detail["messages"])
    resolution = "已核实商品情况，处理说明已同步。"
    assert change(client, "POST", path + "/actions", {
        "action": "resolve", "expected_version": detail["version"], "resolution": resolution,
    }).json["status"] == "resolved"
    login(client, "customer1")
    assert client.get(f"/api/v1/tickets/{number}").json["resolution"] == resolution
    timeline = client.get(f"/api/v1/conversations/{conversation}/messages").json["items"]
    assert sum(item["text"] == reply["text"] for item in timeline) == 1
    assert any(item["role"] == "staff" and resolution in item["text"] for item in timeline)
    assert change(client, "POST", f"/tickets/{number}/replies", extra).status_code == 200
    assert change(client, "POST", f"/tickets/{number}/replies", {**extra, "request_id": str(uuid4())}).status_code == 409


def test_chat_keeps_other_intents_when_logistics_and_model_are_unavailable(client, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from app.chat import worker
    from app.conversation_graph import graph

    def unavailable_model(*_args):
        raise TimeoutError("Injected model timeout")

    def unavailable_tracking(*_args):
        raise SQLAlchemyError("Injected logistics read failure")

    monkeypatch.setattr(worker, "model_router", lambda _config: unavailable_model)
    monkeypatch.setattr(graph, "get_tracking", unavailable_tracking)
    login(client, "customer1")
    identifier = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, identifier, "推荐一款手表，查 ORD001 物流，顺便看看优惠")
    assert "暂时无法查询" in answer["text"]
    assert any(block["type"] == "product" for block in answer["payload"]["blocks"])
    assert any(entry["article_key"] == "member-offer" for entry in answer["payload"]["citations"])


def test_chat_keeps_order_and_policy_when_catalog_metadata_is_unavailable(client, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from app.conversation_graph import graph

    def unavailable_categories():
        raise SQLAlchemyError("Injected catalog metadata failure")

    monkeypatch.setattr(graph, "available_categories", unavailable_categories)
    login(client, "customer1")
    identifier = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, identifier, "查 ORD001 物流，顺便看看优惠")
    assert answer["payload"]["blocks"][0]["order_no"] == "ORD001"
    assert any(entry["article_key"] == "member-offer" for entry in answer["payload"]["citations"])


def test_chat_answers_ticket_status_from_the_conversation(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    created = chat_turn(client, conversation, "请帮我转人工客服")
    ticket = created["payload"]["blocks"][-1]
    number = ticket["ticket_no"]

    latest = chat_turn(client, conversation, "上一张工单怎么样了")
    assert number in latest["text"] and "待受理" in latest["text"]
    assert latest["payload"]["blocks"] == [{"type": "ticket", "ticket_no": number,
                                            "kind": "general", "status": "pending"}]

    explicit = chat_turn(client, conversation, f"{number} 处理到哪了")
    assert number in explicit["text"] and "待受理" in explicit["text"]

    login(client, "customer2")
    other = change(client, "POST", "/conversations").json["conversation_id"]
    assert "还没有工单记录" in chat_turn(client, other, "上一张工单怎么样了")["text"]
    assert "没有查到" in chat_turn(client, other, f"{number} 处理到哪了")["text"]

    chat_turn(client, other, "请帮我转人工客服")
    chat_turn(client, other, "我要申请退货")
    ticket_block = chat_turn(client, other, "单号是 ORD003")["payload"]["blocks"][-1]
    assert ticket_block["kind"] == "after_sale"
    listing = chat_turn(client, other, "上一张工单怎么样了")
    assert "有多张工单" in listing["text"] and listing["payload"]["blocks"] == []


def test_messages_filter_by_ticket_stays_within_the_conversation(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, conversation, "请帮我转人工客服")
    assert any(block["type"] == "ticket" for block in answer["payload"]["blocks"])
    items = client.get(f"/api/v1/conversations/{conversation}/messages").json["items"]
    ticket_id = next(item["ticket_id"] for item in items if item["ticket_id"])
    filtered = client.get(f"/api/v1/conversations/{conversation}/messages?ticket_id={ticket_id}").json["items"]
    assert [item["id"] for item in filtered] == [answer["id"]]
    assert client.get(f"/api/v1/conversations/{conversation}/messages?ticket_id=bad").status_code == 400
    other = change(client, "POST", "/conversations").json["conversation_id"]
    assert client.get(f"/api/v1/conversations/{other}/messages?ticket_id={ticket_id}").status_code == 404


def test_chat_filters_products_by_generated_sku_attributes(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, conversation, "推荐一款白色的耳机")
    products = [block for block in answer["payload"]["blocks"] if block["type"] == "product"]
    assert 0 < len(products) <= 5
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import Product
    with Session(client.application.extensions["db_engine"]) as db:
        rows = db.scalars(select(Product).where(Product.sku.in_([block["sku"] for block in products]))).all()
    assert len(rows) == len(products)
    assert all(row.attributes_json["颜色"] == "白色" for row in rows)
    empty = chat_turn(client, conversation, "推荐一款红色的耳机")
    assert [block for block in empty["payload"]["blocks"] if block["type"] == "product"] == []
    assert "没有找到" in empty["text"]


def test_every_seeded_sku_has_attributes(client):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    from app.models import Product
    with Session(client.application.extensions["db_engine"]) as db:
        total = db.scalar(select(func.count()).select_from(Product))
        rows = db.scalars(select(Product)).all()
    assert total >= 300
    assert all(row.attributes_json for row in rows)


def test_admin_can_edit_sku_attributes(client):
    login(client, "admin")
    created = change(client, "POST", "/admin/products", {
        "sku": "QJ-ATTR1", "name": "测试蓝色音箱", "category": "音箱",
        "price_cents": 19900, "stock_qty": 5, "attributes": {"颜色": "蓝色", "连接": "蓝牙"},
    })
    assert created.status_code == 201, created.json
    assert created.json["attributes"] == {"颜色": "蓝色", "连接": "蓝牙"}
    path = f"/admin/products/{created.json['id']}"
    assert change(client, "PATCH", path, {"attributes": {"颜色": "黑色"}}).json["attributes"] == {"颜色": "黑色"}
    assert change(client, "PATCH", path, {"attributes": {}}).json["attributes"] == {}
    invalid = change(client, "PATCH", path, {"attributes": {f"k{index}": "v" for index in range(13)}})
    assert invalid.status_code == 400


def test_a_turn_runs_at_most_three_business_branches(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, conversation, "推荐一款手表，查 ORD001 物流，看看优惠，转人工")
    types = [block["type"] for block in answer["payload"]["blocks"]]
    assert "tracking" in types and "product" in types and "ticket" in types
    assert answer["payload"]["citations"] == []
    assert "下一条消息" in answer["text"]

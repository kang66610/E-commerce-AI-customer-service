from datetime import UTC, datetime, timedelta
from uuid import uuid4

from test_foundation import change, chat_turn, client, login, return_order_skus


def test_faq_prefers_matching_evidence_and_refuses_an_unrelated_promotion(client):
    login(client, "admin")
    article = change(client, "POST", "/admin/kb/articles", {"article_key": "student-voucher", "topic": "promotion"}).json
    version = change(client, "POST", f"/admin/kb/articles/{article['id']}/versions", {
        "title": "学生优惠券", "body": "学生优惠券仅可在开学活动期间领取。", "aliases": ["学生证折扣"],
    }).json
    assert change(client, "POST", f"/admin/kb/articles/{article['id']}/versions/{version['id']}/publish").status_code == 200
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, chat, "请问学生证折扣怎么用？")
    assert answer["payload"]["citations"][0]["version_id"] == version["id"]
    assert "开学活动" in answer["text"]
    no_evidence = chat_turn(client, chat, "我的生日折扣有多少？")
    assert not no_evidence["payload"]["citations"]
    assert "未找到" in no_evidence["text"]


def test_greeting_uses_smalltalk_instead_of_policy_retrieval(client):
    login(client, "customer1")
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, chat, "你好")
    assert "千姬客服" in answer["text"]
    assert "未找到" not in answer["text"] and "店铺政策" not in answer["text"]
    assert "smalltalk" in answer["payload"]["trace"]["intents"]
    assert not answer["payload"]["citations"]
    thanks = chat_turn(client, chat, "谢谢")
    assert "不客气" in thanks["text"]


def test_return_policy_uses_the_item_scope_at_purchase_time(client):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import ArticleVersion, Order, OrderItem

    engine = client.application.extensions["db_engine"]
    with Session(engine) as db:
        order = db.scalar(select(Order).where(Order.order_no == "ORD003"))
        item = db.scalar(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.sku_snapshot))
        sku, category, placed = item.sku_snapshot, item.category_snapshot, order.placed_at
    login(client, "admin")
    article = change(client, "POST", "/admin/kb/articles", {"article_key": "scoped-return", "topic": "return"}).json
    path = f"/admin/kb/articles/{article['id']}/versions"

    def publish(hours):
        draft = change(client, "POST", path, {"title": "指定品类退货", "body": f"签收后 {hours} 小时内申请。",
                                             "category": category, "return_rule": {"eligible_order_statuses": ["delivered"],
                                                                                   "window_hours_after_delivery": hours}}).json
        return change(client, "POST", f"{path}/{draft['id']}/publish").json

    historic = publish(168)
    with Session(engine) as db, db.begin():
        row = db.scalar(select(ArticleVersion).where(ArticleVersion.version_no == 1,
                                                    ArticleVersion.title == "指定品类退货"))
        row.effective_from = row.published_at = placed - timedelta(hours=1)
    publish(1)
    login(client, "customer2")
    path = f"/api/v1/customer/orders/ORD003/return-eligibility?sku={sku}"
    eligibility = client.get(path).json
    assert eligibility["decision"] == "eligible" and eligibility["policy"]["version_id"] == historic["id"]
    chat = change(client, "POST", "/conversations").json["conversation_id"]
    answer = chat_turn(client, chat, f"ORD003 的 {sku} 能退吗？")
    assert answer["payload"]["citations"][0]["version_id"] == historic["id"]
    exported = client.application.test_cli_runner().invoke(args=["export-support-evidence"])
    assert exported.exit_code == 0 and historic["id"] in exported.output
    assert sku not in exported.output and "能退吗" not in exported.output


def test_tracker_binding_uses_owned_shipment_and_preserves_last_good_snapshot(client, monkeypatch):
    import app.providers

    login(client, "admin")
    order = next(row for row in client.get("/api/v1/admin/orders").json["items"] if row["order_no"] == "ORD001")
    tracker = "trk_contract123"
    newest = datetime.now(UTC) - timedelta(hours=1)
    payload = {"id": tracker, "mode": "test", "tracking_code": order["shipment"]["tracking_no"],
               "carrier": "USPS", "status": "in_transit", "updated_at": newest.isoformat(),
               "tracking_details": [{"status": "in_transit", "datetime": newest.isoformat(),
                                     "tracking_location": {"city": "San Jose"}}]}
    client.application.config["EASYPOST_API_KEY"] = "fixture-key"
    monkeypatch.setattr(app.providers, "get_json", lambda *_args: payload)
    path = f"/admin/orders/{order['id']}/shipment/sync"
    result = change(client, "POST", path, {"tracker_id": tracker})
    assert result.status_code == 200, result.json
    assert result.json["shipment"]["source"] == "easypost"
    assert result.json["shipment"]["last_location"] == "San Jose"
    payload["updated_at"] = (newest - timedelta(minutes=1)).isoformat()
    payload["tracking_details"][0]["tracking_location"] = {"city": "Outdated"}
    assert change(client, "POST", path, {"tracker_id": tracker}).json["shipment"]["last_location"] == "San Jose"
    payload["tracking_code"] = "WRONG"
    assert change(client, "POST", path, {"tracker_id": tracker}).status_code == 409
    login(client, "customer1")
    assert client.get("/api/v1/customer/orders/ORD001/tracking").json["shipment"]["last_location"] == "San Jose"

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import Shipment
    login(client, "admin")

    def detach_tracker(_url, _key):
        with Session(client.application.extensions["db_engine"]) as db, db.begin():
            row = db.scalar(select(Shipment).where(Shipment.tracking_no == order["shipment"]["tracking_no"]))
            row.tracker_id, row.source, row.synced_at = None, "manual", datetime.now(UTC)
        return {**payload, "tracking_code": order["shipment"]["tracking_no"]}

    monkeypatch.setattr(app.providers, "get_json", detach_tracker)
    assert change(client, "POST", path, {"tracker_id": tracker}).status_code == 409


def test_return_refund_comes_from_matching_provider_receipt(client, monkeypatch):
    import app.providers

    client.application.config["STRIPE_API_KEY"] = "sk_test_contract"
    login(client, "customer2")
    sku = return_order_skus(client)[0]
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    number = chat_turn(client, conversation, f"帮我给 ORD003 的 {sku} 申请退货")["payload"]["blocks"][-1]["ticket_no"]
    ticket_path = f"/tickets/{number}"
    before = client.get("/api/v1" + ticket_path).json["return_case"]
    assert before["status"] == "requested"
    login(client, "customer1")
    assert change(client, "POST", ticket_path + "/return-shipment", {
        "expected_version": before["version"], "request_id": str(uuid4()), "tracking_no": "RET1234",
    }).status_code == 404
    login(client, "admin")
    order = next(row for row in client.get("/api/v1/admin/orders").json["items"] if row["order_no"] == "ORD003")
    intent = {"id": "pi_contract123", "object": "payment_intent", "amount_received": order["total_cents"] - 300,
              "currency": "cny", "status": "succeeded", "livemode": False,
              "metadata": {"order_no": "ORD003", "discount_cents": "300"}}
    refund = {"id": "re_contract123", "object": "refund", "amount": 100, "currency": "cny", "livemode": False,
              "payment_intent": intent["id"], "status": "pending", "metadata": {"return_case_id": before["id"]}}
    monkeypatch.setattr(app.providers, "get_json", lambda url, _key: intent if "/payment_intents/" in url else refund)
    assert change(client, "POST", f"/admin/orders/{order['id']}/payment", {"payment_reference": intent["id"]}).status_code == 200

    def act(action, case, **values):
        return change(client, "POST", f"/staff/tickets/{number}/return-actions", {
            "action": action, "expected_version": case["version"], "request_id": str(uuid4()), **values,
        })

    approved = act("approve_return", before).json
    login(client, "customer2")
    shipped = change(client, "POST", ticket_path + "/return-shipment", {
        "expected_version": approved["version"], "request_id": str(uuid4()), "tracking_no": "RET1234",
    }).json
    assert shipped["status"] == "return_shipped"
    actual = chat_turn(client, conversation, "ORD003 这单实际优惠了多少钱？")
    assert "3.00" in actual["text"] and "实付" in actual["text"]
    login(client, "admin")
    inspected = act("accept_inspection", shipped).json
    assert act("approve_refund", inspected, amount_cents=order["total_cents"] + 1).status_code == 409
    ready = act("approve_refund", inspected, amount_cents=100).json
    pending = act("sync_refund", ready, refund_reference=refund["id"]).json
    assert pending["status"] == "refund_pending"
    refund["status"], refund["amount"] = "succeeded", 101
    assert act("sync_refund", pending, refund_reference=refund["id"]).status_code == 409
    refund["amount"] = 100
    assert act("sync_refund", pending, refund_reference=refund["id"]).json["status"] == "refunded"
    login(client, "customer2")
    assert "退款成功" in chat_turn(client, conversation, "ORD003 退款进度")["text"]

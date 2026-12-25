from dataclasses import replace
from importlib import import_module
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import tools
from app.chat import worker
from app.models import Order, Ticket
from test_foundation import client, login, change, chat_turn


def start(client):
    login(client, "customer1")
    return change(client, "POST", "/conversations").json["conversation_id"]


def order(client):
    return next(o for o in client.get("/api/v1/customer/orders").json["items"] if o["order_no"] == "ORD002")


def test_timeout_rolls_back_order(client, monkeypatch):
    chat = start(client)
    chat_turn(client, chat, "帮我取消 ORD002")
    spec = tools.TOOLS["cancel_order"]
    clock = tools.monotonic
    def delay(*args):
        value = spec.handler(*args)
        monkeypatch.setattr(tools, "monotonic", lambda: clock() + 100)
        return value
    monkeypatch.setitem(tools.TOOLS, "cancel_order", replace(spec, handler=delay))
    assert "超时" in chat_turn(client, chat, "确认取消")["text"]
    assert order(client)["status"] == "processing"


def test_confirmation_is_specific_and_bound(client):
    chat = start(client)
    preview = chat_turn(client, chat, "帮我取消 ORD002")
    chat_turn(client, chat, "确认")
    assert order(client)["status"] == "processing"
    assert preview["payload"]["confirmation"]["expected"] == "确认取消"
    result = change(client, "POST", f"/conversations/{chat}/turns", {
        "client_message_id": str(uuid4()), "text": "确认取消", "confirmation_id": str(uuid4())})
    assert result.status_code == 409


def test_paid_cancel_requires_receipt(client, monkeypatch):
    chat = start(client)
    with Session(client.application.extensions["db_engine"]) as db, db.begin():
        row = db.scalar(select(Order).where(Order.order_no == "ORD002"))
        row.paid_cents = row.total_cents
        row.discount_cents = 0
        row.stripe_payment_id = "pi_Audit"
        row.payment_live = False
        row.payment_verified_at = datetime.now(UTC)
        oid, paid = row.id, row.total_cents
    chat_turn(client, chat, "取消订单 ORD002")
    assert "待退款" in chat_turn(client, chat, "确认取消")["text"]
    assert order(client)["cancel_refund_status"] == "pending"
    path = f"/admin/orders/{oid}/cancel-refund"
    data = {"refund_reference": "re_Audit"}
    assert change(client, "POST", path, data).status_code == 403
    login(client, "admin")
    receipt = dict(id="re_Audit", object="refund", currency="cny", livemode=False,
                   payment_intent="pi_Audit", amount=paid-1, status="succeeded")
    monkeypatch.setattr(import_module("app.admin"), "stripe_refund", lambda _: receipt)
    assert change(client, "POST", path, data).status_code == 409
    receipt["amount"] = paid
    for _ in range(2):
        assert change(client, "POST", path, data).json["cancel_refund_status"] == "refunded"


def test_handoff_fences_worker(client):
    chat = start(client)
    engine = client.application.extensions["db_engine"]
    path = f"/conversations/{chat}"
    change(client, "POST", path+"/turns", {"text": "查订单", "client_message_id": str(uuid4())})
    claim = worker.claim_one(engine)
    body = {"client_message_id": str(uuid4())}
    response = change(client, "POST", path+"/handoff", body)
    assert response.status_code == 200
    assert change(client, "POST", path+"/handoff", body).json == response.json
    assert worker.finalize(engine, claim, permanent_error="LATE") is False
    with Session(engine) as db:
        assert len(db.scalars(select(Ticket)).all()) == 1


def test_worker_health(client):
    assert client.get("/api/v1/health/workers").status_code == 503
    engine = client.application.extensions["db_engine"]
    worker.heartbeat(engine, "test")
    assert client.get("/api/v1/health/workers").status_code == 200
    worker.heartbeat(engine, "test", datetime.now(UTC)-timedelta(minutes=5))
    assert client.get("/api/v1/health/workers").status_code == 503


def test_fallback(monkeypatch):
    from app.conversation_graph import graph
    def fail(*args):
        raise TimeoutError()
    monkeypatch.setattr(graph, "retrieve_knowledge", fail)
    monkeypatch.setattr(graph, "retrieve_faq", lambda *args: [])
    assert graph.faq_agent({"text":"优惠","route":{"category":"","faq_topics":["promotion"],"return_check":False}}, None)["status"] == "NO_EVIDENCE"


def test_privacy():
    from app.privacy import redact
    raw = "姓名张三，手机号13800000000，订单ORD009，广东省深圳市南山区科技园1号"
    assert all(piece not in redact(raw) for piece in ["张三","13800000000","ORD009","科技园"])
    assert "优惠" in redact("最近有什么优惠？")


def test_changed_order_invalidates_confirmation(client):
    chat = start(client)
    chat_turn(client, chat, "帮我取消 ORD002")
    with Session(client.application.extensions["db_engine"]) as db, db.begin():
        row = db.scalar(select(Order).where(Order.order_no == "ORD002"))
        row.shipping_address = "地址已由其他渠道修改"
    assert "已失效" in chat_turn(client, chat, "确认取消")["text"]
    assert order(client)["status"] == "processing"


def test_handoff_queued_and_other_account(client):
    chat = start(client)
    path = f"/conversations/{chat}"
    change(client, "POST", path+"/turns", {"text":"物流", "client_message_id":str(uuid4())})
    def request_human():
        return change(client, "POST", path+"/handoff", {"client_message_id":str(uuid4())})
    login(client, "customer2")
    assert request_human().status_code == 404
    login(client, "customer1")
    assert request_human().status_code == request_human().status_code == 200
    assert worker.claim_one(client.application.extensions["db_engine"]) is None
    assert len(client.get("/api/v1"+path+"/tickets").json["items"]) == 1


def test_remote_rewrite_omits_history_and_identifiers(client, monkeypatch):
    from app import rag
    import langchain_openai
    from types import SimpleNamespace
    captured = []
    def invoke(messages):
        captured.extend(messages)
        return SimpleNamespace(content="退货要多久")
    monkeypatch.setattr(langchain_openai, "ChatOpenAI", lambda **kwargs: SimpleNamespace(invoke=invoke))
    client.application.config.update(CHAT_MODEL="dummy", CHAT_MODEL_API_KEY="dummy", RAG_QUERY_REWRITE=True)
    with client.application.app_context():
        clear = "ORD001 可以退货吗？13800000000"
        assert rag.rewrite_query(clear, [{"role":"customer","text":"秘密地址112号"}]) == clear
        assert not captured
        rag.rewrite_query("那多久呢？", [{"role":"customer","text":"ORD001 退货，秘密地址112号 13800000000"}])
    assert captured and all(term not in str(captured) for term in ("ORD001", "13800000000", "秘密地址"))


def test_payment_after_admin_cancel_is_pending(client, monkeypatch):
    login(client, "admin")
    with Session(client.application.extensions["db_engine"]) as db:
        row = db.scalar(select(Order).where(Order.order_no == "ORD002"))
        oid, total = row.id, row.total_cents
    path = f"/admin/orders/{oid}"
    assert change(client, "PATCH", path, {"status":"cancelled"}).json["cancel_refund_status"] is None
    receipt = dict(id="pi_Late", object="payment_intent", amount_received=total, currency="cny",
                   status="succeeded", livemode=False, metadata={"order_no":"ORD002"})
    monkeypatch.setattr(import_module("app.admin"), "stripe_payment", lambda _: receipt)
    result = change(client, "POST", path+"/payment", {"payment_reference":"pi_Late"})
    assert result.json["cancel_refund_status"] == "pending"

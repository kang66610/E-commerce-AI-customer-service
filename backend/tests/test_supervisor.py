from threading import Barrier, Lock
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_foundation import client
from flask import Flask
from sqlalchemy.exc import SQLAlchemyError

from app.conversation_graph import graph
from app.conversation_graph.supervisor import authorize, expert, prioritize, valid
from app.model_usage import UsageHandler, summarize_usage
from app.tracing import _current


def invoke(monkeypatch, question, **fields):
    monkeypatch.setattr(graph, "available_categories", lambda: ["耳机"])
    flow = graph.build_graph(None)
    return flow.invoke({"text": question, "context": {}, **fields},
                       context=graph.ActorContext(Flask(__name__), uuid4()))


def test_parallel_branch_failure_only_retries_failed_expert(monkeypatch):
    barrier = Barrier(2, timeout=4)
    calls = []

    def product_agent(state, customer):
        calls.append("product")
        if calls.count("product") == 1:
            barrier.wait()
            raise SQLAlchemyError("temporary")
        return graph.result("OK", "耳机结果")

    def faq_agent(state, customer):
        calls.append("faq")
        barrier.wait()
        return graph.result("OK", "政策结果", evidence=[{"article_key": "test"}])

    monkeypatch.setattr(graph, "product_agent", product_agent)
    monkeypatch.setattr(graph, "faq_agent", faq_agent)
    answer = invoke(monkeypatch, "推荐500元以内的耳机，会员有什么优惠？")
    assert calls.count("product") == 2 and calls.count("faq") == 1
    assert answer["answer"] == "耳机结果\n\n政策结果"
    assert answer["trace"]["supervisor"] == {"rounds": 2, "retries": ["product"]}


def test_vision_delegates_to_catalog_and_checks_evidence(monkeypatch):
    def observe(state, actor):
        return {**graph.result("OK"), "delegate": {"category": "耳机"}}

    def visual(state, customer, category):
        assert category == "耳机"
        authorize("search_products")
        return graph.result("OK", "不可用商品", blocks=[{"type": "product", "in_stock": False}])

    monkeypatch.setattr(graph, "image_evidence", observe)
    monkeypatch.setattr(graph, "visual_candidates", visual)
    answer = invoke(monkeypatch, "看图找同款", attachment_id=str(uuid4()))
    assert "不可用商品" not in answer["answer"]
    assert answer["trace"]["supervisor"]["rounds"] == 3
    assert answer["trace"]["nodes"][-1]["status"] == "UNAVAILABLE"


def test_advisor_cannot_invent_choices_or_authorize_writes():
    choices = ["a", "b"]
    with expert("product", lambda *_: 1):
        assert prioritize("test", choices, str) == ["b", "a"]
        with pytest.raises(PermissionError):
            authorize("query_order")
        with pytest.raises(PermissionError):
            authorize("cancel_order")
    with expert("product", lambda *_: -1):
        assert prioritize("test", choices, str) == choices
    proposal = graph.result("OK", action_proposal={"tool": "cancel_order", "params": {"order_no": "ORD001"}})
    assert not valid("product", proposal, {})
    assert not valid("action", proposal, {"action": {"confirmed": False}})


def test_token_usage_missing_and_priced():
    scope = dict(start=monotonic(), spans=[], lock=Lock())
    token = _current.set(scope)
    try:
        callback = UsageHandler({"CHAT_MODEL": "example", "CHAT_MODEL_INPUT_CNY_PER_M": "2",
                                 "CHAT_MODEL_OUTPUT_CNY_PER_M": "6"}, "CHAT_MODEL")
        callback.on_llm_end(SimpleNamespace(llm_output={"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}}),
                            run_id=uuid4())
        callback.on_llm_error(TimeoutError("private"), run_id=uuid4())
        assert summarize_usage(scope["spans"]) == dict(calls=2, missing=1, input=100, output=50, cost=.0005, priced=1)
        assert "private" not in str(scope)
    finally:
        _current.reset(token)


def test_only_owned_order_can_supply_product_category(client):
    from test_foundation import change, chat_turn, login
    from app.models import Order
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    with Session(client.application.extensions["db_engine"]) as db:
        order = db.scalar(select(Order).where(Order.order_no == "ORD001"))
        category = order.items[0].category_snapshot
        for item in order.items:
            item.category_snapshot = category
        db.commit()

    for account in ("customer1", "customer2"):
        login(client, account)
        conversation = change(client, "POST", "/conversations").json["conversation_id"]
        reply = chat_turn(client, conversation, "帮我查 ORD001 物流，再推荐同类商品")
        cards = reply["payload"]["blocks"]
        assert reply["payload"]["trace"]["supervisor"]["rounds"] == 2
        if account == "customer1":
            assert {c["category"] for c in cards if c["type"] == "product"} == {category}
        else:
            assert not cards and "不能确定" in reply["text"]


def test_estimate_uses_reported_cache_only_for_known_provider():
    scope = dict(start=monotonic(), spans=[], lock=Lock())
    token = _current.set(scope)
    try:
        for host in ("api.xiaomimimo.com", "example.com"):
            handler = UsageHandler({"CHAT_MODEL": "mimo-v2.6-flash", "CHAT_MODEL_BASE_URL": f"https://{host}/v1"},
                                   "CHAT_MODEL")
            handler.record(uuid4(), {"prompt_tokens": 1000, "completion_tokens": 100,
                                     "prompt_tokens_details": {"cached_tokens": 500}})
        known, unknown = scope["spans"]
        assert known["cost_cny"] == .00071
        assert unknown["cost_cny"] is None
    finally:
        _current.reset(token)

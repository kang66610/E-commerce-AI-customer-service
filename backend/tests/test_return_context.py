from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from flask import Flask

from app import rag
from app.conversation_graph import graph
from app.conversation_graph.router import ModelRoute, resolve_route


def classify(*_):
    return ModelRoute(intents=["return_policy"], policy_topic="delivery")


def lookup():
    return {"kind": "order_lookup", "return_check": True,
            "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()}


@pytest.mark.parametrize("question", ["退货运费由谁承担？", "售后运费谁出", "我想问退货邮费怎么算", "退货快递费多少钱"])
def test_independent_fee_question_overrides_stale_lookup(question):
    for model in (None, classify):
        route = resolve_route(question, {"pending": lookup(), "active_order_no": "ORD001"}, [], model)
        assert route["intents"] == ["faq"]
        assert route["faq_topics"] == ["return"]
        assert not route["return_check"] and not route["orders"] and not route["missing_fields"]


def test_model_policy_does_not_create_order_context():
    model = lambda *_: ModelRoute(intents=["return_policy"])
    for question in ("退货期限多久？", "七天无理由从哪天开始算？"):
        route = resolve_route(question, {"pending": lookup()}, [], model)
        assert route["intents"] == ["faq"] and route["faq_topics"] == ["return"]
    for reference in ("这单", "我的订单", "这笔", "那笔", "ORD002"):
        assert resolve_route(reference + "符合条件吗？", {}, [], model)["specific_return"]
    followup = resolve_route("ORD002", {"pending": lookup()}, [],
                             lambda *_: ModelRoute(intents=["ticket_status", "order_tracking"]))
    assert followup["intents"] == ["return_policy"]
    assert followup["specific_return"] and followup["orders"] == ["ORD002"]
    assert not resolve_route("这单能退吗？", {}, [])["general_return"]


def test_filter_only_suppresses_order_eligibility(monkeypatch):
    seen = []
    def retrieve(q, topics, *args):
        seen.append(topics)
        return [], {}
    monkeypatch.setattr(graph, "retrieve_knowledge", retrieve)
    for question in ("这单能退吗？", "退货运费由谁承担？", "这单能退吗，退货运费由谁承担？"):
        route = resolve_route(question, {}, [])
        graph.faq_agent({"route": route, "text": question}, None)
    assert seen == [["return"], ["return"]]


def test_rewrite_only_uses_last_relevant_customer_topic(monkeypatch):
    import langchain_openai
    app = Flask(__name__)
    app.config.update(CHAT_MODEL="dummy", CHAT_MODEL_API_KEY="dummy")
    sent = []
    outputs = iter(["查询：", "退货运费由商家承担。", "退货优惠和运费", "退货运费由谁承担？"])
    def invoke(messages):
        sent.append(messages)
        return SimpleNamespace(content=next(outputs))
    monkeypatch.setattr(langchain_openai, "ChatOpenAI", lambda **kw: SimpleNamespace(invoke=invoke))
    recent = [{"role": "customer", "text": "会员优惠"}, {"role": "customer", "text": "退货需要什么？"},
              {"role": "assistant", "text": "发票"}]
    with app.app_context():
        for q in ("退货运费由谁承担？", "那售后运费谁付？", "发票怎么开？", "可以开电子发票吗？"):
            assert rag.rewrite_query(q, recent) == q
        assert not sent
        for _ in range(3):
            assert rag.rewrite_query("那运费呢？", recent) == "那运费呢？"
        assert rag.rewrite_query("那运费呢？", recent) == "退货运费由谁承担？"
        assert all("优惠" not in str(messages) and "发票" not in str(messages) for messages in sent)

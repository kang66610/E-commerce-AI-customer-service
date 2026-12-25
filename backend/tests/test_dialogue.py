import pytest

from app.conversation_graph.router import ModelRoute, resolve_route
from test_foundation import change, chat_turn, client, login


def route(text, context, model=None):
    return resolve_route(text, context, ["键盘", "耳机", "手表"], model)


@pytest.mark.parametrize("message", ["换一单，ORD004呢？", "不用取消订单，只查物流 ORD004", "查一下ORD004的物流"])
def test_model_cannot_start_an_action(message):
    def confused(*args):
        return ModelRoute(intents=["cancel_order", "modify_address", "refund_request", "human_handoff"])
    plan = route(message, {}, confused)
    assert plan["intents"] == ["order_tracking"] and not plan["action"]


def test_independent_branches_and_stale_slots():
    context = {"pending": {"kind": "action_order", "action": "cancel_order", "expires_at": "2099-01-01T00:00:00Z"}}
    assert not route("查ORD001物流", context)["action"]
    assert route("确认修改", {})["action"]["expired"]
    assert route("最近有什么优惠？", {}, lambda *_: ModelRoute(intents=["product", "faq"]))["intents"] == ["faq"]
    context["pending"].update(kind="action_address", order_no="ORD002")
    assert not route("请给我推荐一款300元以内的耳机", context)["action"]
    assert route("ORD001 实付和当前会员优惠分别是多少？", {})["intents"] == ["order_payment", "faq"]
    plan = route("ORD001查物流，ORD002能退吗？", {})
    assert plan["scoped_reads"] == {"ORD001": ["query_logistics"], "ORD002": ["check_return_eligibility"]}


def test_focus_is_not_an_unbounded_history():
    ctx = {"focus": ["order"], "active_order_no": "ORD001", "order_choices": ["ORD001", None]}
    assert route("那能退吗？", ctx)["order_no"] == "ORD001"
    assert not route("第二单能退吗？", ctx)["orders"]
    assert route("退货期限多久", ctx)["intents"] == ["faq"]
    ctx["focus"] = ["product"]
    assert not route("能退吗？", ctx)["orders"]
    assert not route("帮我取消订单", ctx)["action"]["order_no"]
    ctx.update(focus=["ticket"], ticket_choices=["TK987654"])
    assert route("那处理到哪了", ctx)["intents"] == ["ticket_status"]
    assert route("那处理到哪了", ctx)["ticket_numbers"] == ["TK987654"]


def test_only_bounded_focus_sent_to_classifier():
    calls = []
    def classify(message, categories, *, hints):
        calls.append(hints)
        return ModelRoute(intents=["product"])
    classify.accepts_focus = True
    ctx = {"focus": ["product"], "product_filters": {"category": "耳机", "choices": ["QJ-001"]},
           "active_order_no": "ORD001", "policy_focus": {"title": "private"}}
    route("它多少钱", ctx, classify)
    route("推荐一款手表", ctx, classify)
    assert calls == [{"product": True, "category": "耳机"}, {}]


def test_multi_turn_read_only_chains(client):
    login(client, "customer1")
    conversation = change(client, "POST", "/conversations").json["conversation_id"]
    def say(text):
        return chat_turn(client, conversation, text)
    prompt = say("推荐300元以内的商品，顺便查物流")["text"]
    assert "订单号" in prompt and "哪一类" in prompt
    assert "ORD001" in say("ORD001")["text"]
    choices = say("耳机")["payload"]["blocks"]
    assert len(choices) > 1 and all(p["price_cents"] <= 30000 for p in choices)
    assert "第几款" in say("它多少钱？")["text"]
    for question, number in [("第二款多少钱", 1), ("它还有库存吗", 1), ("那第一款呢", 0)]:
        assert [b["sku"] for b in say(question)["payload"]["blocks"]] == [choices[number]["sku"]]
    answer = say("查ORD001物流，ORD002能退吗？")["text"]
    assert "ORD001 的包裹" in answer and "ORD002 的退货资格" in answer and "ORD001 的退货资格" not in answer
    first = say("前一单呢？")["text"]
    assert "ORD001 的包裹" in first and "退货资格" not in first
    say("查ORD001和ORD002的物流")
    assert "订单号" in say("这单能退吗")["text"]
    assert "ORD002 的退货资格" in say("后一单能退吗")["text"]
    assert "ORD001 的退货资格" in say("那另一单呢")["text"]
    assert "没有查到订单" in say("查ORD003物流")["text"]
    assert "订单号" in say("那能退吗")["text"]

import json
from pathlib import Path

from app.conversation_graph.router import resolve_route


CATEGORIES = ["手表", "耳机", "键盘", "音箱", "配件"]
REGRESSION = Path(__file__).parent / "fixtures" / "support_regression.json"


def route(content, context=None):
    return resolve_route(content, context or {}, CATEGORIES)


def test_router_reports_intents_filters_and_missing_fields():
    plan = route("推荐一款 500 元以内的手表，顺便查一下物流，有什么优惠？")
    assert plan["intents"] == ["product", "order_tracking", "faq"]
    assert plan["policy_topic"] == "promotion"
    assert plan["missing_fields"] == ["order_no"]
    assert plan["product_filters"] == {"terms": [], "category": "手表", "brand": None,
                                       "attributes": {}, "max_price_cents": 50000}


def test_router_marks_return_and_ticket_intents():
    plan = route("我要申请退货")
    assert plan["intents"] == ["return_policy", "return_request"]
    assert plan["policy_topic"] == "return"
    assert plan["missing_fields"] == ["order_no"]

    question = route("上一张工单怎么样了")
    assert question["intents"] == ["ticket_status"] and question["missing_fields"] == []

    explicit = route("TK261210123456ABCDEF 处理到哪了")
    assert explicit["intents"] == ["ticket_status"]
    assert explicit["ticket_numbers"] == ["TK261210123456ABCDEF"]


def test_router_keeps_ticket_status_out_of_handoff_and_order_lookup():
    plan = route("转人工，顺便看看工单进度")
    assert plan["intents"] == ["human_handoff"] and "ticket_status" not in plan["intents"]

    order = route("查 ORD001 物流，顺便看看优惠")
    assert order["intents"] == ["order_tracking", "faq"] and order["order_no"] == "ORD001"


def test_router_reports_product_category_gap_and_unknown():
    product = route("推荐一款商品")
    assert product["intents"] == ["product"] and product["missing_fields"] == ["product_category"]

    greeting = route("你好")
    assert greeting["intents"] == ["smalltalk"] and greeting["policy_topic"] is None
    unknown = route("火星天气怎么样")
    assert unknown["intents"] == ["unknown"] and unknown["policy_topic"] is None


def test_router_extracts_category_specific_attributes():
    watch = route("推荐一款黑色的手表")
    assert watch["product_filters"]["attributes"] == {"颜色": "黑色"}
    keyboard = route("想要无线的机械键盘")
    assert keyboard["product_filters"]["attributes"] == {"连接": "无线", "轴体": "机械"}


def test_labeled_regression_set_matches_expected_routes():
    cases = json.loads(REGRESSION.read_text(encoding="utf-8"))
    assert len(cases) >= 10
    for case in cases:
        expected = case["expected"]
        assert isinstance(expected["evidence"], list) and isinstance(expected["action"], str), case["id"]
        plan = resolve_route(case["message"], case.get("context", {}), CATEGORIES)
        assert plan["intents"] == expected["intents"], case["id"]
        assert plan["order_no"] == expected["order_no"], case["id"]
        assert plan["policy_topic"] == expected["policy_topic"], case["id"]
        assert plan["missing_fields"] == expected["missing_fields"], case["id"]

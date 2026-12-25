from types import SimpleNamespace

import langchain_openai
import pytest

from app.conversation_graph.router import ModelRoute, classify_with_recovery, model_router, resolve_route
from app.vision import Observation, remote_observation


def test_nullable_tool_arguments_are_normalized_without_relaxing_intent_validation():
    route = ModelRoute(intents=["product"], category="null", policy_topic=" null ", max_price_cents="NULL")
    assert route.policy_topic is route.category is route.max_price_cents is None
    for bad in [{"intents": ["new_tool"]}, {"policy_topic": "invented"}, {"max_price_cents": -1}]:
        with pytest.raises(ValueError):
            ModelRoute.model_validate({"intents": ["faq"], **bad})


@pytest.mark.parametrize("first", [None, {"intents": ["product"], "policy_topic": "invalid"}, TimeoutError()])
def test_classifier_retries_only_once_and_uses_redacted_input(monkeypatch, first):
    calls = []
    def chain(_schema, method):
        def invoke(messages):
            calls.append((method, messages))
            if method == "function_calling":
                return ModelRoute(intents=["order_tracking"])
            if isinstance(first, Exception):
                raise first
            return first
        return SimpleNamespace(invoke=invoke)
    monkeypatch.setattr(langchain_openai, "ChatOpenAI", lambda **kw: SimpleNamespace(with_structured_output=chain))
    classify = model_router({"CHAT_MODEL": "test", "CHAT_MODEL_API_KEY": "test"})
    result = resolve_route("查 ORD001 的物流", {}, [], classify)
    assert result["router"] == "model" and result["order_no"] == "ORD001"
    assert [c[0] for c in calls] == ["json_mode", "function_calling"]
    assert calls[0][1][1] == calls[1][1][1] and "ORD001" not in str(calls)


def test_classifier_exhaustion_and_non_retryable_errors():
    from unittest.mock import Mock
    empty = Mock()
    empty.invoke.return_value = None
    route = resolve_route("查 ORD001 的物流", {}, [], lambda *_: classify_with_recovery(empty, empty, [("system", "test")]))
    assert empty.invoke.call_count == 2 and route["router"] == "fallback"
    assert route["tracking"] and not route["action"]
    failure = Mock()
    failure.invoke.side_effect = PermissionError()
    with pytest.raises(PermissionError):
        classify_with_recovery(failure, failure, [("system", "test")])
    assert failure.invoke.call_count == 1


@pytest.mark.parametrize("setting", ["disabled", "enabled", None])
def test_router_forwards_configured_mimo_thinking_mode(monkeypatch, setting):
    options = {}

    def chat_openai(**kwargs):
        options.update(kwargs)
        return SimpleNamespace(with_structured_output=lambda *_args, **_kwargs: object())

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", chat_openai)
    model_router({"CHAT_MODEL": "mimo-v2.6-flash", "CHAT_MODEL_API_KEY": "unit-test-key",
                  "CHAT_MODEL_BASE_URL": "https://api.xiaomimimo.com/v1", "CHAT_MODEL_THINKING": setting})
    expected = {"thinking": {"type": setting}} if setting else None
    assert options.get("extra_body") == expected


def test_vision_router_forwards_thinking_mode_and_normalized_image(monkeypatch):
    options, messages = {}, []

    def invoke(value):
        messages.extend(value)
        return Observation(category="键盘")

    def chat_openai(**kwargs):
        options.update(kwargs)
        def structured(_schema, *, method):
            assert method == "json_mode"
            return SimpleNamespace(invoke=invoke)
        return SimpleNamespace(with_structured_output=structured)

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", chat_openai)
    config = {"VISION_MODEL": "mimo-v2.6-flash", "CHAT_MODEL_API_KEY": "unit-test-key",
              "CHAT_MODEL_BASE_URL": "https://api.xiaomimimo.com/v1", "CHAT_MODEL_THINKING": "disabled"}
    assert remote_observation(b"\xff\xd8\xff", ["键盘"], config).category == "键盘"
    assert options["extra_body"] == {"thinking": {"type": "disabled"}}
    assert messages[-1][1][-1]["image_url"]["url"] == "data:image/jpeg;base64,/9j/"


def test_reply_composer_requires_configuration_and_returns_a_lead(monkeypatch):
    from app.conversation_graph.router import reply_composer

    assert reply_composer({}) is None

    def chat_openai(**_kwargs):
        return SimpleNamespace(invoke=lambda _messages: SimpleNamespace(content="我来帮你看看。"))

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", chat_openai)
    compose = reply_composer({"CHAT_MODEL": "mimo-v2.6-flash", "CHAT_MODEL_API_KEY": "unit-test-key"})
    assert compose({"intents": ["faq"]}) == "我来帮你看看。"


def test_reply_falls_back_to_the_template_when_the_model_fails():
    from app.conversation_graph.graph import reply

    state = {"text": "ORD001 到哪了", "route": {"intents": ["order_tracking"]},
             "results": [{"status": "OK", "data": {"text": "包裹运输中。", "blocks": []}, "evidence_refs": [],
                          "context_patch": {}, "pending": None, "proposal": None}], "context": {}}

    def broken(_payload):
        raise TimeoutError("Injected reply timeout")

    assert reply(state, broken)["answer"] == "包裹运输中。"
    assert reply(state, lambda _payload: "我帮你查到了。")["answer"] == "我帮你查到了。\n\n包裹运输中。"
    assert reply(state, lambda _payload: "已经签收，退款也已到账。")["answer"] == "包裹运输中。"

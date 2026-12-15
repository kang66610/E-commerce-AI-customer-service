from types import SimpleNamespace

import langchain_openai
import pytest

from app.conversation_graph.router import model_router
from app.vision import Observation, remote_observation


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

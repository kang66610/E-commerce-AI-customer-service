"""Record provider-reported usage only. Prices are optional RMB per million tokens."""
from decimal import Decimal, InvalidOperation
from time import monotonic
from urllib.parse import urlparse

from langchain_core.callbacks import BaseCallbackHandler

from .tracing import span


def estimate(usage, rates):
    try:
        prices = [Decimal(str(rate)) for rate in rates]
        if not all(p.is_finite() and 0 <= p <= 1_000_000 for p in prices):
            return None
        return float(sum(price * n for price, n in zip(prices, usage)) / 1_000_000)
    except (InvalidOperation, ValueError):
        return None


class UsageHandler(BaseCallbackHandler):
    run_inline = True

    def __init__(self, config, key):
        self.model = config[key]
        self.rates = [config.get(key + suffix) for suffix in ("_INPUT_CNY_PER_M", "_OUTPUT_CNY_PER_M")]
        self.cached_rate = config.get(key + "_CACHED_CNY_PER_M")
        # Reference only, not an invoice. https://mimo.mi.com/platform/docs/zh-CN/price
        if (not any(self.rates) and self.model == "mimo-v2.6-flash"
                and urlparse(config.get("CHAT_MODEL_BASE_URL") or "").hostname == "api.xiaomimimo.com"):
            self.rates = ["1", "2"]
            self.cached_rate = self.cached_rate or "0.02"
        self.running = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self.running[run_id] = monotonic()

    def record(self, run_id, usage, failed=False):
        start = self.running.pop(run_id, monotonic())
        with span("model.usage") as row:
            row.update(model=self.model, call_ms=round((monotonic() - start) * 1000))
            numbers = [usage.get("input_tokens", usage.get("prompt_tokens")),
                       usage.get("output_tokens", usage.get("completion_tokens"))]
            if all(type(n) is int and n >= 0 for n in numbers):
                details = usage.get("prompt_tokens_details") or usage.get("input_token_details") or {}
                cached = details.get("cached_tokens", details.get("cache_read", 0)) if isinstance(details, dict) else 0
                if type(cached) is not int or not 0 <= cached <= numbers[0]:
                    cached = 0
                cost = estimate([numbers[0] - cached, numbers[1], cached],
                                [*self.rates, self.cached_rate or self.rates[0]])
                row.update(input_tokens=numbers[0], output_tokens=numbers[1], cached_tokens=cached, cost_cny=cost)
            else:
                row["status"] = "error" if failed else "unreported"

    def on_llm_end(self, response, *, run_id, **kwargs):
        usage = (response.llm_output or {}).get("token_usage") or {}
        if not usage and response.generations and response.generations[0]:
            message = getattr(response.generations[0][0], "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
        self.record(run_id, usage)

    def on_llm_error(self, error, *, run_id, **kwargs):
        self.record(run_id, {}, True)


def summarize_usage(spans):
    calls = [s for s in spans if s["name"] == "model.usage"]
    return dict(calls=len(calls), missing=sum("input_tokens" not in s for s in calls),
                input=sum(s.get("input_tokens", 0) for s in calls),
                output=sum(s.get("output_tokens", 0) for s in calls),
                cost=sum(s.get("cost_cny") or 0 for s in calls),
                priced=sum(s.get("cost_cny") is not None for s in calls))


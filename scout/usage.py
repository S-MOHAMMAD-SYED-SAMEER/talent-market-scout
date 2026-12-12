"""Counts the tokens of every LLM call and estimates what they cost."""

from threading import Lock
from typing import NamedTuple

from langchain_core.callbacks import BaseCallbackHandler

from scout import config


class Call(NamedTuple):
    model: str
    tokens_in: int
    tokens_out: int  # includes the model's thinking


class UsageMeter(BaseCallbackHandler):
    """LangChain calls `on_llm_end` after every answer, also when the answer is unusable."""

    def __init__(self):
        self.calls: list[Call] = []
        self._lock = Lock()  # batches run side by side

    def on_llm_end(self, response, **kwargs) -> None:
        message = response.generations[0][0].message
        used = message.usage_metadata or {"input_tokens": 0, "output_tokens": 0}
        name = message.response_metadata.get("model_name", "unknown model")
        with self._lock:
            self.calls.append(Call(name, used["input_tokens"], used["output_tokens"]))

    def report(self) -> str:
        """One line per model and a total, for the end of a run."""
        if not self.calls:
            return "LLM use: no answers received"
        lines = ["LLM use (tokens as reported by the provider, cost estimated from list prices):"]
        for model in sorted({call.model for call in self.calls}):
            calls = [call for call in self.calls if call.model == model]
            note = "; nothing on the free tier" if model.startswith("gemini") else ""
            lines.append(f"  {model}: {describe(calls)}{note}")
        return "\n".join([*lines, f"  Total: {describe(self.calls)}"])


def describe(calls: list[Call]) -> str:
    tokens_in, tokens_out = sum(call.tokens_in for call in calls), sum(call.tokens_out for call in calls)
    costs = [cost_of(call) for call in calls]
    cost = "unknown cost" if None in costs else f"about ${sum(costs):.4f}"
    return f"{len(calls)} call{'s' if len(calls) > 1 else ''}, {tokens_in:,} tokens in, {tokens_out:,} out, {cost}"


def cost_of(call: Call) -> float | None:
    """US dollars for one call, or None if we have no price for the model."""
    name = next((name for name in config.PRICES if call.model.startswith(name)), None)
    if name is None:
        return None
    price_in, price_out = config.PRICES[name]
    if name == config.CLAUDE_SMALL and call.tokens_in > config.HAIKU_LONG_PROMPT:
        price_in, price_out = config.HAIKU_LONG_PRICE
    return (call.tokens_in * price_in + call.tokens_out * price_out) / 1_000_000

"""Which models a run may use, and what it costs. No real model is called."""

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from tenacity import wait_none

from scout import config
from scout.graph import build_graph
from scout.llm import ScoutLLM, get_llm
from scout.usage import Call, UsageMeter, cost_of
from tests.conftest import FakeChatModel, clear_check, fake_jobs

LITE, FLASH, HAIKU, SONNET = "gemini-3.5-flash-lite", "gemini-3.8-flash", "claude-haiku-5-5", "claude-sonnet-5-5"


def names(models) -> list[str]:
    return [name for name, _ in models]


@pytest.mark.parametrize(
    "provider, allow_claude, small, writers",
    [
        ("gemini", False, [LITE, FLASH], [FLASH, LITE]),  # the default: Claude is never used
        ("gemini", True, [LITE, FLASH, HAIKU], [FLASH, LITE, SONNET]),
        ("claude", False, [HAIKU, LITE, FLASH], [SONNET, FLASH, LITE]),
    ],
)
def test_models_per_provider(monkeypatch, provider, allow_claude, small, writers):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    monkeypatch.setattr(config, "ALLOW_CLAUDE_FALLBACK", allow_claude)
    llm = get_llm()
    assert names(llm.small.models) == small
    assert names(llm.writer.models) == writers


@pytest.mark.parametrize("provider, planner", [("claude", SONNET), ("gemini", LITE)])
def test_which_model_plans_the_searches(monkeypatch, provider, planner):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    assert names(get_llm().planner.models)[0] == planner


def test_the_better_model_only_writes_the_wording(make_client):
    """The Gemini setup, where the better model has only 20 free requests a day."""
    small, writer = FakeChatModel([clear_check()]), FakeChatModel([])
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    llm = ScoutLLM([("small", small)], [("writer", writer)], retry_wait=wait_none())
    build_graph(llm, client).invoke({"request_text": "Software Engineer, Austin"}, {"configurable": {"thread_id": "1"}})

    assert len(small.prompts) == 3  # clarity, plan, one batch
    assert len(writer.prompts) == 1
    assert writer.prompts[0].startswith("Write the wording")


def test_the_better_model_can_also_plan_the_searches(make_client):
    """The Claude setup."""
    small, writer = FakeChatModel([clear_check()]), FakeChatModel([])
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    llm = ScoutLLM([("small", small)], [("writer", writer)], writers_plan=True, retry_wait=wait_none())
    build_graph(llm, client).invoke({"request_text": "Software Engineer, Austin"}, {"configurable": {"thread_id": "1"}})

    assert [prompt.split()[0] for prompt in small.prompts] == ["You", "Read"]  # clarity, one batch
    assert [prompt.split()[0] for prompt in writer.prompts] == ["Plan", "Write"]
    assert (small.fetch_rounds, writer.fetch_rounds) == (0, 1)  # it also issues the searches


@pytest.mark.parametrize(
    "call, dollars",
    [
        (Call(SONNET, 1_000_000, 100_000), 3.00),
        (Call(HAIKU, 100_000, 10_000), 0.015),
        (Call(HAIKU, 200_000, 10_000), 0.125),  # long prompts cost more
        (Call("gemini-3.8-flash-001", 1_000_000, 0), 0.75),  # providers may add a version
        (Call("new-model", 1_000, 1_000), None),
    ],
)
def test_cost_of_one_call(call, dollars):
    assert cost_of(call) == (pytest.approx(dollars) if dollars is not None else None)


def answer(model: str, tokens_in: int, tokens_out: int) -> LLMResult:
    usage = {"input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out}
    message = AIMessage(content="", usage_metadata=usage, response_metadata={"model_name": model})
    return LLMResult(generations=[[ChatGeneration(message=message)]])


def test_report_adds_up_all_calls():
    meter = UsageMeter()
    assert meter.report() == "LLM use: no answers received"
    for result in (answer(HAIKU, 50_000, 4_000), answer(HAIKU, 1_000, 100), answer(SONNET, 1_000, 1_000)):
        meter.on_llm_end(result)
    report = meter.report()
    assert "claude-haiku-5-5: 2 calls, 51,000 tokens in, 4,100 out, about $0.0072" in report
    assert "Total: 3 calls, 52,000 tokens in, 5,100 out, about $0.0192" in report

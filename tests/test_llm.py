"""Retries and the fallback to the second provider. No real model is called."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from tenacity import wait_none

from scout.llm import LLMUnavailable, ScoutLLM
from scout.schemas import PlannedSearch

PLAN = PlannedSearch(title_variants=["data analyst"], location="Bangalore", date_posted="all")


class ScriptedModel:
    """Returns or raises the scripted results in order (the last one repeats)."""

    def __init__(self, *results):
        self.results, self.calls = list(results), 0

    def with_structured_output(self, schema, method):
        return self

    def invoke(self, prompt, config=None):
        self.calls += 1
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(result, Exception):
            raise result
        return result


def make(first, second=None):
    models = [("gemini", first)] + ([("claude", second)] if second else [])
    return ScoutLLM(models, retry_wait=wait_none())


def test_retries_the_same_model_first():
    first, second = ScriptedModel(RuntimeError("429 too many requests"), PLAN), ScriptedModel(PLAN)
    llm = make(first, second)
    assert llm.ask(PlannedSearch, "plan") == PLAN
    assert (first.calls, second.calls, llm.problems) == (2, 0, [])


def test_falls_back_and_stays_on_the_second_model():
    first, second = ScriptedModel(RuntimeError("429 too many requests")), ScriptedModel(PLAN)
    llm = make(first, second)
    llm.ask(PlannedSearch, "plan")
    llm.ask(PlannedSearch, "plan again")
    assert (first.calls, second.calls) == (3, 2)
    assert "switched to claude" in llm.problems[0]


def test_daily_quota_is_not_retried():
    first, second = ScriptedModel(RuntimeError("429 GenerateRequestsPerDay")), ScriptedModel(PLAN)
    make(first, second).ask(PlannedSearch, "plan")
    assert first.calls == 1


def test_unusable_answer_is_retried():
    first = ScriptedModel(None, PLAN)
    assert make(first).ask(PlannedSearch, "plan") == PLAN
    assert first.calls == 2


def test_clear_error_when_every_model_fails():
    with pytest.raises(LLMUnavailable, match="gemini failed"):
        make(ScriptedModel(RuntimeError("down"))).ask(PlannedSearch, "plan")


def test_batches_failing_together_switch_only_once():
    """Both batches see the first model fail at the same moment. Neither may skip the second model."""
    failing_together = Barrier(2, timeout=10)

    class FailsTogether(ScriptedModel):
        def invoke(self, prompt, config=None):
            failing_together.wait()
            raise RuntimeError("PerDay quota used up")  # not retried, so each batch fails once

    llm = make(FailsTogether(), ScriptedModel(PLAN))
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda prompt: llm.ask(PlannedSearch, prompt), ["batch 1", "batch 2"]))
    assert answers == [PLAN, PLAN]
    assert len(llm.problems) == 1

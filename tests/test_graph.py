"""The graph: both decisions, the pause, the broaden loop and API failures."""

import pytest
from langgraph.types import Command

from scout.graph import build_graph, route_after_clarity, route_after_count
from tests.conftest import clear_check, fake_jobs, fake_llm, unclear_check

THREAD = {"configurable": {"thread_id": "test-run"}}
REQUEST = {"request_text": "Software Engineer, Austin"}


# ---------- The two routing decisions ----------


@pytest.mark.parametrize(
    "is_clear, rounds, expected",
    [(True, 0, "plan_search"), (False, 0, "clarify"), (False, 1, "clarify"), (False, 2, "plan_search")],
)
def test_route_after_clarity(is_clear, rounds, expected):
    assert route_after_clarity({"is_clear": is_clear, "clarify_rounds": rounds}) == expected


@pytest.mark.parametrize(
    "count, retries, credits, expected",
    [
        (15, 0, 0, "analyse"),  # enough
        (14, 0, 0, "broaden"),  # too few
        (14, 1, 0, "broaden"),
        (14, 2, 0, "analyse"),  # retries used up
        (14, 0, 12, "analyse"),  # credits used up
    ],
)
def test_route_after_count(count, retries, credits, expected):
    state = {"postings": [{}] * count, "broaden_retries": retries, "credits_used": credits}
    assert route_after_count(state) == expected


# ---------- The pause ----------


def test_clear_request_never_pauses(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert "__interrupt__" not in result
    assert result["clarify_rounds"] == 0
    assert len(result["postings"]) == 20
    assert result["data_is_thin"] is False
    assert result["brief_markdown"]


def test_pause_and_resume_on_the_same_thread(make_client):
    client, server = make_client(fake_jobs("Software Engineer", 20))
    llm = fake_llm([unclear_check(), clear_check()])
    graph = build_graph(llm, client)

    paused = graph.invoke({"request_text": "Engineer, Texas"}, THREAD)
    assert paused["__interrupt__"][0].value["questions"] == unclear_check().questions
    assert graph.get_state(THREAD).next == ("clarify",)  # frozen at clarify
    assert server.requests == []  # nothing was spent before the answer

    result = graph.invoke(Command(resume=["Software", "Austin only"]), THREAD)
    assert result["questions_asked"] == unclear_check().questions
    assert result["answers_given"] == ["Software", "Austin only"]
    assert "Austin only" in llm.models[0][1].prompts[1]  # the second check saw the answers
    assert result["role"] == "software engineer"
    assert result["brief_markdown"]


def test_two_vague_answers_then_continue_with_an_assumption(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    graph = build_graph(fake_llm([unclear_check(), unclear_check(), unclear_check()]), client)

    graph.invoke({"request_text": "Engineer, Texas"}, THREAD)
    second = graph.invoke(Command(resume=["not sure", "any"]), THREAD)
    assert "__interrupt__" in second
    result = graph.invoke(Command(resume=["whatever", "dunno"]), THREAD)

    assert "__interrupt__" not in result
    assert result["clarify_rounds"] == 2
    assert any("software engineer in the whole state" in note for note in result["assumptions"])


def test_clear_verdict_without_a_location_still_pauses(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    result = build_graph(fake_llm([clear_check(location="")]), client).invoke(REQUEST, THREAD)
    assert len(result["__interrupt__"][0].value["questions"]) == 1


# ---------- The broaden loop ----------


def test_broadens_once_when_that_is_enough(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 8), fake_jobs("Software Engineer", 8, start=8))
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert result["broaden_retries"] == 1
    assert len(result["postings"]) == 16
    assert result["data_is_thin"] is False


def test_broaden_stops_after_two_retries_and_says_so(make_client):
    client, server = make_client(fake_jobs("Software Engineer", 3))
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert len(server.requests) == 3  # first search + 2 retries
    assert result["broaden_retries"] == 2
    assert len(result["broaden_log"]) == 2
    assert len(result["postings"]) == 3  # the repeats were not counted again
    assert result["data_is_thin"] is True
    assert any("Thin data: only 3" in note for note in result["assumptions"])


def test_broadened_location_is_really_searched(make_client):
    """The plan beats the model's own location, and the area is widened only once."""
    client, server = make_client(fake_jobs("Software Engineer", 3))
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    places = [request.url.params["query"].split(" jobs in ")[1] for request in server.requests]
    assert places == ["Austin, Texas", "Texas", "Texas"]
    assert any("widened from 'Austin, Texas' to 'Texas'" in note for note in result["assumptions"])


# ---------- Limits and failures ----------


def test_model_cannot_exceed_the_search_limits(make_client):
    client, server = make_client(fake_jobs("Software Engineer", 20))
    llm = fake_llm([clear_check()], searches_per_fetch=5, num_pages=9)
    build_graph(llm, client).invoke(REQUEST, THREAD)

    assert len(server.requests) == 3
    assert all(request.url.params["num_pages"] == "2" for request in server.requests)


def test_run_stops_at_twelve_credits(make_client):
    client, _ = make_client(503)  # every attempt fails but still counts
    llm = fake_llm([clear_check()], searches_per_fetch=3, num_pages=2)
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    assert result["credits_used"] == 12
    assert result["broaden_retries"] == 0  # no point in broadening without credits
    assert any("credit limit reached" in error for error in result["errors"])


def test_api_errors_are_stored_and_the_run_finishes(make_client):
    client, _ = make_client(403)
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert result["errors"] == ["JSearch returned HTTP 403"] * 3  # one per round, none repeated
    assert result["postings"] == []
    assert result["brief_markdown"]


def test_model_that_requests_no_search_does_not_crash(make_client):
    client, server = make_client(fake_jobs("Software Engineer", 20))
    result = build_graph(fake_llm([clear_check()], searches_per_fetch=0), client).invoke(REQUEST, THREAD)

    assert server.requests == []
    assert len(result["errors"]) == 3
    assert result["brief_markdown"]

"""The graph: both decisions, the pause, the broaden loop and API failures."""

import pytest
from langgraph.types import Command

from scout.graph import build_graph, route_after_clarity, route_after_count, route_after_plan
from scout.nodes import apply_edits, next_titles
from tests.conftest import clear_check, fake_jobs, fake_llm, unclear_check

THREAD = {"configurable": {"thread_id": "test-run"}}
REQUEST = {"request_text": "Software Engineer, Austin"}


# ---------- The two routing decisions ----------


@pytest.mark.parametrize(
    "is_clear, rounds, expected",
    [(True, 0, "choose_currency"), (False, 0, "clarify"), (False, 1, "clarify"), (False, 2, "choose_currency")],
)
def test_route_after_clarity(is_clear, rounds, expected):
    assert route_after_clarity({"is_clear": is_clear, "clarify_rounds": rounds}) == expected


@pytest.mark.parametrize(
    "count, retries, credits, expected",
    [
        (15, 0, 0, "split_batches"),  # enough
        (14, 0, 0, "broaden"),  # too few
        (14, 1, 0, "broaden"),
        (14, 2, 0, "split_batches"),  # retries used up
        (14, 0, 12, "split_batches"),  # credits used up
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


# ---------- The second pause: review the plan ----------


REVIEW = {**REQUEST, "wants_plan_review": True}


def test_route_after_plan():
    assert route_after_plan({"wants_plan_review": True}) == "review_plan"
    assert route_after_plan({"wants_plan_review": False}) == "fetch"


def test_plan_is_shown_before_any_credit_is_spent(make_client):
    client, server = make_client(fake_jobs("Software Engineer", 20))
    graph = build_graph(fake_llm([clear_check()]), client)

    plan = graph.invoke(REVIEW, THREAD)["__interrupt__"][0].value["plan"]
    assert plan["title_variants"] == ["software engineer"]
    assert server.requests == []

    result = graph.invoke(Command(resume=plan), THREAD)
    assert result["brief"]["run_notes"]["plan_decision"] == "Approved without changes"
    assert len(server.requests) == 1


def test_edited_plan_is_searched_and_described(make_client):
    client, server = make_client(fake_jobs("Data Engineer", 20))
    graph = build_graph(fake_llm([clear_check()], searches_per_fetch=2), client)
    graph.invoke(REVIEW, THREAD)
    edits = {"title_variants": ["data engineer", "etl developer"], "location": "Dallas", "date_posted": "week"}
    result = graph.invoke(Command(resume=edits), THREAD)

    assert sorted(request.url.params["query"] for request in server.requests) == [
        "data engineer jobs in Dallas", "etl developer jobs in Dallas",
    ]  # fmt: skip
    assert {request.url.params["date_posted"] for request in server.requests} == {"week"}
    brief = result["brief"]
    assert (brief["role"], brief["location"], brief["area_searched"]) == ("data engineer", "Dallas", "Dallas")
    assert "Edited by the user (titles: data engineer, etl developer; location: Dallas; dates: week)" in result["brief_markdown"]


def test_both_pauses_work_in_one_run(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    graph = build_graph(fake_llm([unclear_check(), clear_check()]), client)

    assert "questions" in graph.invoke(REVIEW, THREAD)["__interrupt__"][0].value
    second = graph.invoke(Command(resume=["Software", "Austin"]), THREAD)
    result = graph.invoke(Command(resume=second["__interrupt__"][0].value["plan"]), THREAD)
    assert result["answers_given"] == ["Software", "Austin"]
    assert result["brief_markdown"]


def test_broadening_keeps_the_titles_the_user_chose(make_client):
    """A title for another job is fine if the user typed it, and broadening must not drop it."""
    client, _ = make_client(fake_jobs("Software Engineer", 3))
    graph = build_graph(fake_llm([clear_check()]), client)
    graph.invoke(REVIEW, THREAD)
    result = graph.invoke(Command(resume={"title_variants": ["software engineer", "data analyst"]}), THREAD)
    assert result["search_plan"]["title_variants"][:2] == ["software engineer", "data analyst"]


def test_empty_or_unknown_edits_keep_the_plan():
    plan = {"title_variants": ["a"], "location": "Pune", "country": "in", "date_posted": "all"}
    assert apply_edits(plan, {"title_variants": [" ", ""], "location": " ", "date_posted": "yesterday"}) == plan
    assert apply_edits(plan, {"title_variants": [" b ", "B", "c"]})["title_variants"] == ["b", "c"]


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

    assert len(server.requests) == 4  # 1 title in Austin, 2 titles in Texas, then 1 new title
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
    assert places == ["Austin, Texas", "Texas", "Texas", "Texas"]  # never wider than the state
    assert any("widened from 'Austin, Texas' to 'Texas'" in note for note in result["assumptions"])


# ---------- Limits and failures ----------


FIVE_TITLES = ["software engineer", "software developer", "backend engineer", "frontend engineer", "java software engineer"]


def searches_sent(server) -> list[tuple[str, str]]:
    """(query, pages) of every request that reached the fake server."""
    return [(request.url.params["query"], request.url.params["num_pages"]) for request in server.requests]


def test_python_fixes_titles_order_and_limits(make_client):
    """The fake model asks for 5 searches of 9 pages, two of them not planned. The plan wins."""
    client, server = make_client(fake_jobs("Software Engineer", 3))
    llm = fake_llm([clear_check()], searches_per_fetch=5, num_pages=9)
    llm.models[0][1].plans[0] = FIVE_TITLES
    build_graph(llm, client).invoke(REQUEST, THREAD)

    sent = sorted(searches_sent(server)[:3])  # ToolNode may run them at the same time
    assert sent == sorted((f"{title} jobs in Austin, Texas", "1") for title in FIVE_TITLES[:3])
    second_round = sorted(searches_sent(server)[3:6])
    assert second_round == sorted((f"{title} jobs in Texas", "2") for title in FIVE_TITLES[:3])


def test_next_titles_skips_only_titles_done_in_this_location():
    plan = {"title_variants": ["a", "b", "c"], "location": "Texas"}
    done = [{"title": "a", "location": "Austin"}, {"title": "b", "location": "Texas"}]
    assert next_titles(plan, done) == ["a", "c"]


def test_run_notes_list_every_search(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert result["brief"]["run_notes"]["searches"] == [
        {"query": "software engineer jobs in Austin, Texas", "country": "us", "pages": 1, "postings_found": 20, "error": None}
    ]
    assert "software engineer jobs in Austin, Texas (us, 1 page): 20 postings" in result["brief_markdown"]


def test_run_never_spends_more_than_twelve_credits(make_client):
    client, server = make_client(503)  # every attempt fails but still counts
    llm = fake_llm([clear_check()], searches_per_fetch=3, num_pages=2)
    llm.models[0][1].plans[0] = FIVE_TITLES
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    spent = sum(int(request.url.params["num_pages"]) for request in server.requests)
    assert 10 < spent <= 12
    assert result["credits_used"] == spent
    assert any("credit limit reached" in error for error in result["errors"])


def test_api_errors_are_stored_and_the_run_finishes(make_client):
    client, _ = make_client(403)
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert result["errors"] == ["JSearch returned HTTP 403"] * 4  # one per search, none repeated
    assert result["postings"] == []
    assert result["brief_markdown"]


def test_llm_outage_after_fetching_still_gives_a_brief(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 5))  # too few, so it wants to broaden
    llm = fake_llm([clear_check()])
    llm.models[0][1].plans = [["software engineer"]]  # the next LLM question fails
    llm.models[0][1].read_batch = llm.models[0][1].write_wording = fail
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    assert result["brief"]["run_notes"]["postings_analysed"] == 5
    assert "5 relevant postings" in result["brief"]["summary"]
    assert any("Could not broaden" in problem for problem in result["brief"]["run_notes"]["problems"])


def fail(prompt):
    raise RuntimeError("the model is down")


@pytest.mark.parametrize("made_by_model", [0, 1, 2, 3])
def test_guardrail_adds_the_searches_the_model_skipped(make_client, made_by_model):
    client, server = make_client(fake_jobs("Software Engineer", 20))
    llm = fake_llm([clear_check()], searches_per_fetch=made_by_model)
    llm.models[0][1].plans[0] = FIVE_TITLES[:3]
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    queries = [f"{title} jobs in Austin, Texas" for title in FIVE_TITLES[:3]]
    assert sorted(query for query, _ in searches_sent(server)) == sorted(queries)  # always all three
    added = result["brief"]["run_notes"]["searches_added"]
    assert added == [f"{query} (1 page)" for query in queries[made_by_model:]]  # and exactly the skipped ones
    assert result["brief_markdown"].count("Search added by the guardrail") == 3 - made_by_model


def test_guardrail_keeps_the_pages_the_model_chose(make_client):
    """Second round: the model wants 2 pages of the first title. The added search reads 1."""
    client, server = make_client(fake_jobs("Software Engineer", 3))
    llm = fake_llm([clear_check()], searches_per_fetch=1, num_pages=2)
    llm.models[0][1].plans[0] = FIVE_TITLES[:2]
    build_graph(llm, client).invoke(REQUEST, THREAD)
    second_round = dict(searches_sent(server)[2:5])
    assert second_round["software engineer jobs in Texas"] == "2"
    assert second_round["software developer jobs in Texas"] == "1"

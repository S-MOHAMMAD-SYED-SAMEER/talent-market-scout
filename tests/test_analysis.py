"""Batching, numbers, confidence, outlook and the final brief."""

from datetime import date
from threading import Barrier

import pytest

from scout import brief, stats
from scout.analysis import split_batches
from scout.graph import build_graph, send_batches
from scout.jsearch import to_posting
from scout.schemas import BatchFacts, BriefWording, InsightWording, MarketBrief, PostingFacts, SkillAliases
from tests.conftest import clear_check, fake_llm

THREAD = {"configurable": {"thread_id": "test-run"}}
REQUEST = {"request_text": "Software Engineer, Austin"}


def synthetic_jobs(count: int) -> dict:
    """Made-up postings with known totals, because the free API plan cannot supply 200+.

    Every posting asks for Python, every 2nd for Postgres or PostgreSQL in turn,
    and every 5th states $100,000 to $140,000.
    """
    jobs = []
    for n in range(count):
        skills = ["Python", "python"]
        if n % 2 == 0:
            skills.append("Postgres" if n % 4 == 0 else "PostgreSQL")
        pay = "\nPay: $100,000 - $140,000 a year" if n % 5 == 0 else ""
        jobs.append(
            {
                "job_id": f"id-{n}",
                "job_title": "Software Engineer",
                "employer_name": f"Company {n}",
                "job_location": "Austin, TX",
                "job_description": f"Skills: {', '.join(skills)}{pay}",
            }
        )
    return {"data": {"jobs": jobs}}


# ---------- More than 200 postings ----------


def test_250_postings_are_read_in_batches_and_merged(make_client):
    client, _ = make_client(synthetic_jobs(250))
    llm = fake_llm([clear_check()])
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    batch_prompts = [prompt for prompt in llm.models[0][1].prompts if "### Posting 1\n" in prompt]
    sizes = [prompt.count("### Posting ") for prompt in batch_prompts]
    assert sorted(sizes, reverse=True) == [40, 40, 40, 40, 40, 40, 10]  # they may start in any order

    numbers = result["analysis"]
    assert numbers["demand"]["postings"] == 250
    assert numbers["skills"] == [{"skill": "Python", "postings": 250}, {"skill": "PostgreSQL", "postings": 125}]
    assert numbers["compensation"]["postings_with_pay"] == 50
    assert numbers["compensation"]["disclosure_percent"] == 20
    assert numbers["compensation"]["median"] == 120_000
    assert len(result["brief"]["sources"]) == 250


def test_one_failed_batch_does_not_lose_the_others(make_client):
    client, _ = make_client(synthetic_jobs(100))
    llm = fake_llm([clear_check()])
    model = llm.models[0][1]
    read_batch = model.read_batch
    model.read_batch = lambda prompt: fail() if prompt.count("### Posting ") == 20 else read_batch(prompt)
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    assert result["analysis"]["postings_read_for_skills"] == 80
    assert any("Batch 3 could not be read" in error for error in result["errors"])


def fail():
    raise RuntimeError("the model is down")


def test_batches_cover_every_posting_once():
    batches = split_batches({"postings": list(range(81))})["batches"]
    assert [len(batch["postings"]) for batch in batches] == [40, 40, 1]
    assert sum((batch["postings"] for batch in batches), []) == list(range(81))


def test_one_read_batch_is_sent_per_batch():
    batches = split_batches({"postings": list(range(81))})["batches"]
    assert [(send.node, send.arg["number"]) for send in send_batches({"batches": batches})] == [
        ("read_batch", 1), ("read_batch", 2), ("read_batch", 3),
    ]  # fmt: skip
    assert send_batches({"batches": []}) == "merge"  # nothing to read


def test_batches_really_run_at_the_same_time(make_client):
    """Each call waits until the other has started. One after another, this would time out."""
    both_started = Barrier(2, timeout=10)
    client, _ = make_client(synthetic_jobs(80))
    llm = fake_llm([clear_check()])
    read_batch = llm.models[0][1].read_batch

    def wait_and_read(prompt):
        both_started.wait()
        return read_batch(prompt)

    llm.models[0][1].read_batch = wait_and_read
    result = build_graph(llm, client).invoke(REQUEST, THREAD)
    assert result["analysis"]["postings_read_for_skills"] == 80
    assert [facts["posting_id"] for facts in result["extracted"]] == [f"id-{n}" for n in range(80)]  # order is kept


# ---------- The LLM cannot invent evidence ----------


def test_invented_skills_pay_and_postings_are_dropped(make_client):
    client, _ = make_client(synthetic_jobs(20))
    llm = fake_llm([clear_check()])
    llm.models[0][1].read_batch = lambda prompt: BatchFacts(
        postings=[
            PostingFacts(posting=1, skills=["Python", "Kubernetes"], pay_quote="$900,000 a year"),
            PostingFacts(posting=1, skills=["Python"], pay_quote=""),  # repeated
            PostingFacts(posting=99, skills=["Python"], pay_quote=""),  # does not exist
        ],
        other_names=[],
    )
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    # Kubernetes is in no posting. Python is in all 20, also in the 19 that the model skipped.
    assert result["analysis"]["skills"] == [{"skill": "Python", "postings": 20}]
    assert result["salaries"] == []
    assert result["analysis"]["pay_quotes_rejected"] == {"the quote is not in the posting": 1}
    assert any("skipped 19 of 20" in error for error in result["errors"])


def test_skill_counts_come_from_the_text_and_the_run_notes_say_so(make_client):
    """The model lists Python for nobody but the first posting, and names an alias for it."""
    client, _ = make_client(synthetic_jobs(20))
    llm = fake_llm([clear_check()])
    facts = [PostingFacts(posting=n, skills=["Python"] if n == 1 else [], pay_quote="") for n in range(1, 21)]
    aliases = [SkillAliases(name="Python", aliases=["PostgreSQL"])]
    llm.models[0][1].read_batch = lambda prompt: BatchFacts(postings=facts, other_names=aliases)
    result = build_graph(llm, client).invoke(REQUEST, THREAD)

    assert result["analysis"]["skills"] == [{"skill": "Python", "postings": 20}]
    assert all(source["skills"] == ["Python"] for source in result["brief"]["sources"])  # the JSON adds up
    assert "**Skill counts:** The LLM named the skills" in result["brief_markdown"]


def test_wording_with_an_invented_number_is_replaced(make_client):
    client, _ = make_client(synthetic_jobs(20))
    llm = fake_llm([clear_check()])
    llm.models[0][1].write_wording = lambda prompt: BriefWording(
        summary="Demand grew 35% this year.",
        insights=[InsightWording(key="volume", text="There are 5,000 openings.")],
        job_title="Astronaut",
    )
    result = build_graph(llm, client).invoke(REQUEST, THREAD)["brief"]

    assert "35%" not in result["summary"]
    assert result["insights"][0]["text"] == "The search found 20 relevant postings from 20 employers in Austin, Texas."
    assert result["recommendations"]["job_title"] == "Software Engineer"
    assert len(result["run_notes"]["problems"]) == 2


def test_recommended_title_keeps_the_requested_seniority(make_client):
    """The fake model always suggests 'Senior Software Engineer'."""
    for seniority, expected in (("", "Software Engineer"), ("senior", "Senior Software Engineer")):
        client, _ = make_client(synthetic_jobs(20))
        result = build_graph(fake_llm([clear_check(seniority=seniority)]), client).invoke(REQUEST, THREAD)
        assert result["brief"]["recommendations"]["job_title"] == expected


def test_recommended_title_is_never_copied_from_one_posting(make_client):
    client, _ = make_client(synthetic_jobs(20))
    llm = fake_llm([clear_check()])
    llm.models[0][1].write_wording = lambda prompt: BriefWording(
        summary="", insights=[], job_title="Software Engineer (Java, SQL) - Audit domain, Austin"
    )
    result = build_graph(llm, client).invoke(REQUEST, THREAD)
    assert result["brief"]["recommendations"]["job_title"] == "Software Engineer"


def test_percent_and_count_are_different_numbers():
    assert brief.uses_only("27 postings", "27 of 30 (90%)")
    assert not brief.uses_only("27% of postings", "27 of 30 (90%)")


# ---------- Numbers ----------


def pay(value):
    return {"value": value}


def test_salary_median_and_middle_half():
    result = stats.compensation([pay(v) for v in (100, 200, 300, 400, 500)], postings=20, currency="USD")
    assert (result["p25"], result["median"], result["p75"]) == (200, 300, 400)
    assert result["disclosure_percent"] == 25


def test_too_few_salaries_give_no_range():
    result = stats.compensation([pay(100), pay(200)], postings=20, currency="USD")
    assert (result["median"], result["p25"], result["p75"]) == (150, None, None)
    assert brief.salary_band(result).startswith("Not enough data")


def test_no_salaries_at_all():
    result = stats.compensation([], postings=20, currency="USD")
    assert (result["median"], result["disclosure_percent"]) == (None, 0)


def test_recency_ignores_missing_and_broken_dates():
    dates = ["2026-12-10T00:00:00.000Z", "2026-11-01T00:00:00.000Z", None, "soon"]
    jobs = [to_posting({"job_id": str(n), "job_title": "Analyst", "job_posted_at_datetime_utc": d}) for n, d in enumerate(dates)]
    result = stats.demand(jobs, general_ids=set(), today=date(2026, 12, 12))
    assert (result["postings_with_date"], result["recent_postings"], result["recent_share_percent"]) == (2, 1, 50)


@pytest.mark.parametrize("count, tag", [(0, "Low"), (9, "Low"), (10, "Medium"), (29, "Medium"), (30, "High")])
def test_confidence_thresholds(count, tag):
    assert stats.confidence(count) == tag


@pytest.mark.parametrize(
    "postings, employers, recent, senior, rating",
    [
        (40, 5, 10, 10, "Favourable"),
        (40, 30, 80, 10, "Competitive"),
        (40, 30, 80, 60, "Hard to fill"),
        (15, 15, 80, 60, "Hard to fill"),
        (14, 5, 10, 10, "Competitive"),  # thin data: neutral, never "Favourable"
    ],
)
def test_hiring_outlook_rating(postings, employers, recent, senior, rating):
    numbers = {
        "postings": postings, "employers": employers,
        "recent_share_percent": recent, "senior_share_percent": senior,
    }  # fmt: skip
    assert stats.hiring_outlook(numbers)[0] == rating


def test_senior_share_ignores_searches_that_asked_for_seniors():
    titles = ["Data Analyst", "Senior Data Analyst", "Senior Data Analyst", "Senior Data Analyst"]
    jobs = [to_posting({"job_id": str(n), "job_title": title}) for n, title in enumerate(titles)]
    result = stats.demand(jobs, general_ids={"0", "1"}, today=date(2026, 12, 12))  # 2 and 3: "senior" search
    assert (result["senior_postings"], result["senior_share_percent"]) == (1, 50)


def test_outlook_is_tentative_below_fifteen_postings():
    numbers = {"postings": 14, "employers": 14, "recent_share_percent": 90, "senior_share_percent": 90}
    _, confidence, reason = stats.hiring_outlook(numbers)
    assert confidence == "Low"
    assert reason.startswith("Tentative: based on only 14 postings")
    assert stats.hiring_outlook({**numbers, "postings": 15})[1] == "Medium"


# ---------- The brief ----------


def test_brief_matches_the_schema_and_renders_every_section(make_client):
    client, _ = make_client(synthetic_jobs(40))
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    checked = MarketBrief.model_validate(result["brief"])
    assert {insight.topic for insight in checked.insights} == {"demand", "compensation", "skills"}
    assert checked.recommendations.salary_band == "USD 120,000 to USD 120,000 a year"
    for heading in ("## Summary", "## Insights", "## Recommendations", "## Hiring outlook: ", "## Run notes"):
        assert heading in result["brief_markdown"]


def test_widened_search_says_how_many_postings_are_local(make_client):
    jobs = synthetic_jobs(10)["data"]["jobs"]  # 10 is too few, so the search widens to Texas
    for job in jobs[:6]:
        job["job_location"] = "Dallas, TX"
    client, _ = make_client({"data": {"jobs": jobs}})
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)["brief"]

    assert (result["location"], result["area_searched"]) == ("Austin, Texas", "Texas")
    assert "4 of these 10 postings name Austin, Texas as their location." in result["insights"][1]["text"]


def test_brief_says_how_many_postings_are_remote(make_client):
    jobs = synthetic_jobs(20)["data"]["jobs"]
    for job in jobs[:5]:
        job["job_location"] = "Anywhere"
    client, _ = make_client({"data": {"jobs": jobs}})
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)["brief"]

    assert "5 of these 20 postings give their location as Anywhere" in result["insights"][1]["text"]


def test_pay_outlier_is_kept_and_named_in_the_run_notes(make_client):
    jobs = synthetic_jobs(20)["data"]["jobs"]  # 4 of them state $100,000 to $140,000
    jobs[1]["job_description"] += "\nPay: $300/hr"
    client, _ = make_client({"data": {"jobs": jobs}})
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)

    assert len(result["salaries"]) == 5  # still counted
    assert result["analysis"]["compensation"]["median"] == 120_000
    assert len(result["brief"]["run_notes"]["pay_outliers"]) == 1
    assert '**Possible pay outlier:** "$300/hr" is USD 624,000 a year' in result["brief_markdown"]


def test_no_postings_gives_an_honest_brief(make_client):
    client, _ = make_client({"data": {"jobs": []}})
    result = build_graph(fake_llm([clear_check()]), client).invoke(REQUEST, THREAD)["brief"]

    assert result["summary"].startswith("No relevant postings were found")
    assert result["insights"] == []
    assert result["hiring_outlook"]["rating"] == "Competitive"
    assert "Not enough data" in result["recommendations"]["salary_band"]

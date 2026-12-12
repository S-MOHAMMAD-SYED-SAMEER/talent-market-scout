"""Which postings count for a role, and why others do not."""

import pytest

from scout.relevance import is_in_place, is_same_job, keep_same_job_titles, split_relevant


@pytest.mark.parametrize(
    "title, role, expected",
    [
        ("Sr. Data-Analyst (SQL)", "data analyst", True),
        ("Senior Analyst - Data Analytics", "data analyst", True),
        ("Business Analyst", "data analyst", False),
        ("Data Engineer", "data analyst", False),
        ("Business Analyst", "business analyst", True),  # allowed when it IS the role
        ("Full Stack Developer", "software engineer", True),
        ("Software Engineer", "frontend developer", False),  # not the other way round
        ("Civil Engineer", "software engineer", False),
        ("Level 1 SW Engineer", "software engineer", True),
        ("RN - Night Shift", "registered nurse", True),
        ("Data Analyst", "senior data analyst", True),  # seniority is checked separately
    ],
)
def test_is_same_job(title, role, expected):
    assert is_same_job(title, role) is expected


def test_llm_suggestions_for_other_jobs_are_dropped():
    suggested = ["Data Analyst", "Business Analyst", "Reporting Data Analyst"]
    assert keep_same_job_titles(suggested, "data analyst") == ["data analyst", "Reporting Data Analyst"]


def posting(title):
    return {"title": title, "company": "Acme"}


@pytest.mark.parametrize(
    "seniority, kept",
    [
        ("", ["Senior Data Analyst", "Data Analyst", "Data Analyst Intern"]),
        ("senior", ["Senior Data Analyst", "Data Analyst"]),
        ("junior", ["Data Analyst", "Data Analyst Intern"]),
        ("mid-level", ["Data Analyst"]),
    ],
)
def test_seniority_excludes_only_titles_that_say_otherwise(seniority, kept):
    postings = [posting(t) for t in ("Senior Data Analyst", "Data Analyst", "Data Analyst Intern")]
    relevant, excluded = split_relevant(postings, ["data analyst"], seniority)
    assert [p["title"] for p in relevant] == kept
    assert len(excluded) == 3 - len(kept)


def test_reasons_are_recorded():
    _, excluded = split_relevant(
        [posting("Business Analyst"), posting("Data Analyst Intern")], ["data analyst"], "senior"
    )
    assert [e["reason"] for e in excluded] == [
        "different job title",
        "junior role, but the request was for senior",
    ]


@pytest.mark.parametrize(
    "shown, asked, expected",
    [
        ("Austin, TX (+1 other)", "Austin, Texas", True),
        ("Bengaluru, Karnataka", "Bangalore", True),
        ("Plano, TX", "Austin, Texas", False),
        ("Anywhere", "Austin, Texas", False),
    ],
)
def test_is_in_place(shown, asked, expected):
    assert is_in_place({"location": shown}, asked) is expected

"""Skills: checked against the text, merged, and counted once per posting."""

from scout.jsearch import to_posting
from scout.skills import count_postings_with_any, count_skills, is_in_posting


def test_variants_are_merged_and_counted_once_per_posting():
    counts = dict(count_skills([["Postgres", "PostgreSQL", "SQL"], ["postgresql", "Power-BI"], ["PowerBI", "JS"]]))
    assert counts == {"PostgreSQL": 2, "Power BI": 2, "SQL": 1, "JavaScript": 1}


def test_different_skills_stay_separate():
    counts = dict(count_skills([["Java", "JavaScript", "C++", "C#", "C", "SQL", "MySQL"]]))
    assert len(counts) == 7


def test_skill_must_be_written_in_the_posting():
    job = to_posting({"job_title": "Analyst", "job_description": "Strong SQL, C++ and Power\nBI. JavaScript a plus."})
    assert all(is_in_posting(skill, job) for skill in ("sql", "C++", "Power BI", "JavaScript"))
    assert not any(is_in_posting(skill, job) for skill in ("Java", "Python", "R", ""))


def test_postings_with_any_wanted_skill_uses_merged_names():
    listed = [["data Modelling"], ["Data modelling", "SQL"], ["Postgres"], ["Excel"]]
    assert count_postings_with_any(listed, ["Data modelling", "PostgreSQL"]) == 3

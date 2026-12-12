"""Skills: the LLM names them, Python finds and counts them in the posting texts."""

import pytest

from scout.jsearch import to_posting
from scout.skills import count_skills, find_skills, find_written, is_mentioned


def counts(texts: list[str], listed: list[list[str]], aliases: dict[str, list[str]] | None = None) -> dict[str, int]:
    """Skill -> number of postings. `listed` is what the LLM listed for each text."""
    postings = [to_posting({"job_id": str(n), "job_title": "Job", "job_description": text}) for n, text in enumerate(texts)]
    other_names = [{"name": name, "aliases": names} for name, names in (aliases or {}).items()]
    listed_by_id = {str(n): names for n, names in enumerate(listed)}
    return dict(count_skills(find_skills(postings, listed_by_id, other_names), listed_by_id))


def test_a_skill_the_llm_missed_is_still_counted():
    """Seen in the Austin sample: 8 postings mention Azure, but the LLM listed it for only 5."""
    texts = ["We use Azure."] * 4 + ["Microsoft Azure or AWS", "AZURE DevOps", "cloud (azure)", "Azure/GCP"] + ["No cloud"]
    assert counts(texts, [["Azure"]] * 4 + [[]] * 5)["Azure"] == 8


def test_a_skill_the_llm_never_named_is_not_counted():
    assert counts(["SQL and Tableau"], [["SQL"]]) == {"SQL": 1}


def test_aliases_count_for_the_same_skill_once_per_posting():
    texts = ["CI/CD", "We practise Continuous Integration", "CI-CD and continuous integration", "integration tests"]
    assert counts(texts, [["CI/CD"], [], [], []], {"CI/CD": ["continuous integration"]}) == {"CI/CD": 3}


def test_an_alias_that_means_something_else_is_ignored():
    texts = ["AWS on the cloud", "Azure on the cloud", "cloud", "JavaScript"]
    # "cloud" was given for two skills. "JavaScript" is a skill of its own.
    aliases = {"AWS": ["cloud"], "Azure": ["cloud", "JavaScript"]}
    assert counts(texts, [["AWS"], ["Azure"], [], ["JavaScript"]], aliases) == {"AWS": 1, "Azure": 1, "JavaScript": 1}


def test_the_employers_own_name_is_not_a_skill():
    """Seen in the Austin sample: a posting by Amazon Web Services was counted for AWS."""
    job = {"employer_name": "Amazon Web Services, Inc.", "job_description": "Employer: AMAZON WEB SERVICES, INC. Java."}
    postings = [to_posting({**job, "job_id": "1"}), to_posting({"job_id": "2", "job_description": "AWS"})]
    aliases = [{"name": "AWS", "aliases": ["Amazon Web Services"]}]
    assert find_skills(postings, {"2": ["AWS"]}, aliases) == {"1": [], "2": ["AWS"]}


def test_a_tie_goes_to_the_skill_the_llm_listed_more_often():
    texts = ["GitHub Copilot, React", "GitHub, React"]
    assert list(counts(texts, [["React"], ["GitHub", "React"]])) == ["React", "GitHub"]


def test_short_names_need_a_safe_form_or_the_llm():
    texts = ["Our R&D team", "R programming", "Python or R", "Go to market, go live", "Golang", "C++ and C#", "C programming"]
    listed = [[], [], ["R"], [], ["Go"], [], ["C"]]
    assert counts(texts, listed) == {"R": 2, "Go": 1, "C": 1}


@pytest.mark.parametrize(
    "name, text, expected",
    [
        ("Excel", "advanced Excel", True),
        ("Excel", "grow and excel in your career", False),  # a real sentence from a posting
        ("Power BI", "Power-BI, PowerBI", True),
        ("Java", "JavaScript", False),
        ("C++", "C++/Python", True),
        ("C#", "C#, .NET", True),
        ("C", "C++ and C#", False),
        (".NET", "ASP and .net core", True),
        ("Go", "Go is our main language", False),  # not safe: the LLM must list it
    ],
)
def test_whole_names_in_any_case(name, text, expected):
    assert is_mentioned(name, text) is expected


def test_variants_are_merged():
    texts = ["Postgres", "PostgreSQL", "postgresql and Power-BI", "PowerBI"]
    assert counts(texts, [["Postgres"], ["PostgreSQL"], ["Power-BI"], []]) == {"PostgreSQL": 3, "Power BI": 2}


def test_different_skills_stay_separate():
    names = ["Java", "JavaScript", "C++", "C#", "C", "SQL", "MySQL"]
    assert counts([", ".join(names)], [names]) == dict.fromkeys(names, 1)


def test_a_listed_skill_must_be_written_in_the_posting():
    text = "Strong SQL, C++ and Power\nBI. JavaScript a plus."
    assert all(find_written(skill, text) for skill in ("sql", "C++", "Power BI", "JavaScript"))
    assert not any(find_written(skill, text) for skill in ("Java", "Python", "R", "", " - "))

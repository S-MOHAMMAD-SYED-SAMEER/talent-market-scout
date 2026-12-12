"""Duplicates and relevance."""

from scout.jsearch import to_posting
from scout.stats import is_relevant, remove_duplicates
from tests.conftest import load_fixture


def posting(**changes):
    job = {"job_id": "1", "job_title": "Data Analyst", "employer_name": "Acme", "job_location": "Bengaluru"}
    return to_posting({**job, **changes})


def test_removes_same_id():
    assert len(remove_duplicates([posting(), posting(job_title="Changed title")])) == 1


def test_removes_repost_with_a_new_id():
    assert len(remove_duplicates([posting(), posting(job_id="2", job_title="DATA ANALYST ")])) == 1


def test_keeps_same_title_at_another_company():
    assert len(remove_duplicates([posting(), posting(job_id="2", employer_name="Other")])) == 2


def test_real_postings_fetched_twice_are_counted_once():
    jobs = load_fixture("data_analyst_bangalore")["data"]["jobs"]
    assert len(remove_duplicates([to_posting(job) for job in jobs + jobs])) == 10


def test_relevance_needs_every_word_of_one_title():
    titles = ["data analyst", "business intelligence analyst"]
    assert is_relevant(posting(job_title="Sr. Data-Analyst (SQL)"), titles)
    assert not is_relevant(posting(job_title="Data Engineer"), titles)

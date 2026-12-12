"""JSearch client: cache, retries, limits and errors."""

import httpx
import pytest

from scout.jsearch import JSearchError
from tests.conftest import fake_jobs, load_fixture


def test_reads_the_real_response_shape(make_client):
    client, server = make_client(load_fixture("data_analyst_bangalore"))
    postings = client.search("data analyst jobs in Bangalore", "in")

    assert len(postings) == 10
    assert postings[0]["company"] == "Thermo Fisher Scientific"
    assert postings[0]["min_salary"] is None  # no stated pay stays empty, never estimated
    assert server.requests[0].url.path == "/search-v2"
    assert client.quota_remaining == 150


def test_same_search_is_served_from_cache(make_client):
    client, server = make_client(fake_jobs("Data Analyst", 3))
    first = client.search("data analyst jobs in Bangalore", "in")
    second = client.search("Data Analyst jobs in bangalore", "IN")

    assert first == second
    assert len(server.requests) == 1
    assert client.credits_used == 1


def test_offline_never_calls_the_api(make_client):
    client, server = make_client(fake_jobs("Data Analyst", 3), offline=True)
    with pytest.raises(JSearchError, match="not in the cache"):
        client.search("data analyst jobs in Bangalore", "in")
    assert server.requests == []


@pytest.mark.parametrize("failure", [429, 503, httpx.ReadTimeout("slow")])
def test_retries_temporary_failures(make_client, failure):
    client, server = make_client(failure, fake_jobs("Data Analyst", 3))
    assert len(client.search("data analyst jobs in Bangalore", "in")) == 3
    assert len(server.requests) == 2


def test_gives_up_after_three_attempts(make_client):
    client, server = make_client(503)
    with pytest.raises(JSearchError, match="HTTP 503"):
        client.search("data analyst jobs in Bangalore", "in")
    assert len(server.requests) == 3


def test_does_not_retry_a_wrong_key(make_client):
    client, server = make_client(403)
    with pytest.raises(JSearchError, match="HTTP 403") as error:
        client.search("data analyst jobs in Bangalore", "in")
    assert len(server.requests) == 1
    assert "test-key" not in str(error.value)


def test_credit_limit_also_stops_retries(make_client):
    client, server = make_client(503, max_credits=2)
    with pytest.raises(JSearchError, match="credit limit reached"):
        client.search("data analyst jobs in Bangalore", "in")
    assert len(server.requests) == 2


def test_unexpected_response_is_not_cached(make_client, tmp_path):
    client, _ = make_client({"message": "something else"})
    with pytest.raises(JSearchError, match="unexpected response"):
        client.search("data analyst jobs in Bangalore", "in")
    assert list(tmp_path.iterdir()) == []

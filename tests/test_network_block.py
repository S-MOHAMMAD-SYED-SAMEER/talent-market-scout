"""Proves that the block in conftest.py works, so no test can call a real API."""

import httpx
import pytest


@pytest.mark.parametrize("url", ["https://jsearch.p.rapidapi.com", "http://8.8.8.8"])
def test_external_calls_are_refused(url):
    with pytest.raises(AssertionError, match="tried to use the network"):
        httpx.get(url)

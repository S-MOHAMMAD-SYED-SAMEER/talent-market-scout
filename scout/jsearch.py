"""JSearch client: disk cache, credit limit, timeout and retries.

Create ONE client per run: it counts the credits spent in that run.
"""

import hashlib
import json
import re
from pathlib import Path
from threading import Lock

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from scout import config
from scout.state import Posting

HOST = "jsearch.p.rapidapi.com"
ENDPOINT = "/search-v2"
TIMEOUT_SECONDS = 30
MAX_ATTEMPTS = 3


class JSearchError(Exception):
    """A search failed. The message is safe to show (it never contains the key)."""


class TemporaryJSearchError(JSearchError):
    """Worth retrying: timeout, network problem, rate limit or server error."""


class JSearchClient:
    def __init__(
        self,
        api_key: str,
        cache_dir: Path = config.CACHE_DIR,
        offline: bool = False,
        max_credits: int = config.MAX_CREDITS_PER_RUN,
        transport: httpx.BaseTransport | None = None,  # tests pass a fake one
        retry_wait=wait_exponential(multiplier=2, max=20),  # 2 s, then 4 s
    ):
        self.cache_dir = cache_dir
        self.offline = offline
        self.max_credits = max_credits
        self.retry_wait = retry_wait
        self.credits_used = 0
        self.quota_remaining: int | None = None  # unknown until a live call
        self._lock = Lock()  # ToolNode may run several searches at once
        self._http = httpx.Client(
            base_url=f"https://{HOST}",
            headers={"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": HOST},
            timeout=TIMEOUT_SECONDS,
            transport=transport,
        )

    def search(
        self,
        query: str,
        country: str,
        num_pages: int = 1,
        date_posted: str = "all",
        remote_only: bool = False,
    ) -> list[Posting]:
        """Return postings, from the cache if we have already made this search."""
        params = {"query": query, "country": country.lower(), "num_pages": num_pages}
        if date_posted != "all":  # "all" is the API default
            params["date_posted"] = date_posted
        if remote_only:
            params["work_from_home"] = "true"

        cache_file = self.cache_dir / cache_file_name(params)
        if cache_file.exists():
            body = json.loads(cache_file.read_text(encoding="utf-8"))
        elif self.offline:
            raise JSearchError(f"offline mode: '{query}' is not in the cache")
        else:
            body = self._fetch_with_retries(params)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")

        return [to_posting(job) for job in body["data"]["jobs"] or []]

    def _fetch_with_retries(self, params: dict) -> dict:
        retrying = Retrying(
            retry=retry_if_exception_type(TemporaryJSearchError),
            stop=stop_after_attempt(MAX_ATTEMPTS),
            wait=self.retry_wait,
            reraise=True,
        )
        return retrying(self._fetch_once, params)

    def _fetch_once(self, params: dict) -> dict:
        self._reserve_credits(params["num_pages"])
        try:
            response = self._http.get(ENDPOINT, params=params)
        except httpx.TransportError as error:  # includes timeouts
            raise TemporaryJSearchError(f"JSearch unreachable: {type(error).__name__}") from error

        remaining = response.headers.get("x-ratelimit-requests-remaining", "")
        if remaining.isdigit():  # parallel replies can arrive out of order, so keep the lowest
            known = self.quota_remaining
            self.quota_remaining = int(remaining) if known is None else min(known, int(remaining))

        status = response.status_code
        if status == 429 and self.quota_remaining == 0:
            raise JSearchError("JSearch monthly quota is used up")
        if status == 429 or status >= 500:
            raise TemporaryJSearchError(f"JSearch returned HTTP {status}")
        if status != 200:
            raise JSearchError(f"JSearch returned HTTP {status}")

        try:
            body = response.json()
            body["data"]["jobs"]  # check the shape before we cache it
        except (ValueError, KeyError, TypeError) as error:
            raise JSearchError("JSearch returned an unexpected response") from error
        return body

    def _reserve_credits(self, pages: int) -> None:
        """Count credits BEFORE each attempt, so retries can never pass the limit."""
        with self._lock:
            if self.credits_used + pages > self.max_credits:
                raise JSearchError(
                    f"credit limit reached: {self.credits_used} of {self.max_credits} used in this run"
                )
            self.credits_used += pages


def cache_file_name(params: dict) -> str:
    """Same endpoint + same params (ignoring upper/lower case) = same file."""
    key = json.dumps([ENDPOINT, params], sort_keys=True).lower()
    readable = re.sub(r"[^a-z0-9]+", "-", params["query"].lower()).strip("-")[:60]
    return f"{readable}_{hashlib.sha256(key.encode()).hexdigest()[:12]}.json"


def to_posting(job: dict) -> Posting:
    """Keep only the JSearch fields we use."""
    return Posting(
        id=job.get("job_id") or "",
        title=job.get("job_title") or "",
        company=job.get("employer_name") or "Unknown employer",
        location=job.get("job_location") or "",
        is_remote=bool(job.get("job_is_remote")),
        posted_at=job.get("job_posted_at_datetime_utc"),
        description=job.get("job_description") or "",
        min_salary=job.get("job_min_salary"),
        max_salary=job.get("job_max_salary"),
        salary_period=job.get("job_salary_period"),
        url=job.get("job_apply_link") or "",
    )

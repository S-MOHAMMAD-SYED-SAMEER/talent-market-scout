"""Shared test helpers. Tests never touch the network: no JSearch and no LLM calls."""

import json
import re
import socket
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage
from tenacity import wait_none

from scout import config
from scout.jsearch import JSearchClient
from scout.llm import ScoutLLM
from scout.schemas import BatchFacts, BriefWording, ClarityCheck, InsightWording, PlannedSearch, PostingFacts

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Any connection to another computer fails the test. Windows' asyncio, used by
    Streamlit, connects to this same computer, so local addresses stay allowed."""
    real_connect = socket.socket.connect

    def connect(self, address):
        if address[0] not in ("127.0.0.1", "::1"):
            raise AssertionError(f"a test tried to use the network: {address[0]}")
        return real_connect(self, address)

    def refuse_lookup(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", refuse_lookup)


@pytest.fixture(autouse=True)
def separate_memory(monkeypatch, tmp_path):
    """Tests never read or change the user's own remembered currency."""
    monkeypatch.setattr(config, "MEMORY_FILE", tmp_path / "memory" / "preferences.db")


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def fake_jobs(title: str, count: int, start: int = 0) -> dict:
    """A JSearch response with `count` different postings."""
    jobs = [
        {"job_id": f"{title}-{n}", "job_title": title, "employer_name": f"Company {n}", "job_location": "Austin, TX"}
        for n in range(start, start + count)
    ]
    return {"data": {"jobs": jobs}}


class FakeServer:
    """Stands in for JSearch: returns scripted responses (the last one repeats)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        if isinstance(response, int):
            return httpx.Response(response)
        return httpx.Response(200, json=response, headers={"x-ratelimit-requests-remaining": "150"})


@pytest.fixture
def make_client(tmp_path):
    def make(*responses, **options) -> tuple[JSearchClient, FakeServer]:
        server = FakeServer(*responses)
        client = JSearchClient(
            api_key="test-key",
            cache_dir=tmp_path,
            transport=httpx.MockTransport(server),
            retry_wait=wait_none(),
            **options,
        )
        return client, server

    return make


def clear_check(**changes) -> ClarityCheck:
    values = dict(
        role="software engineer", location="Austin, Texas", country="us", seniority="", work_mode="",
        currency="", is_clear=True, questions=[], best_guess="",
    )  # fmt: skip
    return ClarityCheck(**{**values, **changes})


def unclear_check(**changes) -> ClarityCheck:
    values = dict(
        role="engineer", location="Texas", is_clear=False,
        questions=["Which type of engineer?", "The whole state or one city?"],
        best_guess="software engineer in the whole state of Texas",
    )  # fmt: skip
    return clear_check(**{**values, **changes})


class FakeChatModel:
    """Returns scripted answers instead of calling a model."""

    def __init__(self, clarity: list[ClarityCheck], searches_per_fetch: int = 1, num_pages: int = 1):
        self.clarity = clarity
        self.searches_per_fetch = searches_per_fetch
        self.num_pages = num_pages
        self.plans = [["software engineer"], ["software developer"], ["backend engineer"]]
        self.plan_locations = ["Austin, Texas", "Texas", "United States"]
        self.other_names = []  # what the model says are other names of a skill
        self.prompts = []
        self.fetch_rounds = 0

    def with_structured_output(self, schema, method):
        return _Reply(self._structured, schema)

    def bind_tools(self, tools):
        assert [tool.name for tool in tools] == ["search_jobs"]
        return _Reply(self._tool_calls, None)

    def _structured(self, schema, prompt):
        self.prompts.append(prompt)
        if schema is ClarityCheck:
            return self.clarity.pop(0)
        if schema is BatchFacts:
            return self.read_batch(prompt)
        if schema is BriefWording:
            return self.write_wording(prompt)
        assert schema is PlannedSearch
        return PlannedSearch(title_variants=self.plans.pop(0), location=self.plan_locations.pop(0), date_posted="all")

    def read_batch(self, prompt) -> BatchFacts:
        """Reads the 'Skills:' and 'Pay:' lines of the synthetic postings."""
        facts = []
        for block in prompt.split("### Posting ")[1:]:
            skills = re.search(r"Skills: (.*)", block)
            pay = re.search(r"Pay: (.*)", block)
            facts.append(
                PostingFacts(
                    posting=int(block.split("\n")[0]),
                    skills=skills[1].split(", ") if skills else [],
                    pay_quote=pay[1] if pay else "",
                )
            )
        return BatchFacts(postings=facts, other_names=self.other_names)

    def write_wording(self, prompt) -> BriefWording:
        facts = re.findall(r"^- (\w+): (.*)$", prompt, re.MULTILINE)
        return BriefWording(
            summary="Many employers are hiring. The market is active.",
            insights=[InsightWording(key=key, text=f"In short: {text}") for key, text in facts],
            job_title="Senior Software Engineer",
        )

    def _tool_calls(self, _, prompt):
        """Asks for the first titles listed in the prompt, then for titles nobody planned."""
        self.fetch_rounds += 1
        titles = re.findall(r"^\d+\. (.*)$", prompt, re.MULTILINE) + [f"unplanned job {n}" for n in range(9)]
        calls = [
            {
                "name": "search_jobs",
                "id": f"call-{self.fetch_rounds}-{n}",
                "args": {
                    "title": titles[n].title(),
                    "location": "Austin, Texas",
                    "country": "us",
                    "num_pages": self.num_pages,
                },
            }
            for n in range(self.searches_per_fetch)
        ]
        return AIMessage(content="", tool_calls=calls)


def fake_llm(*args, **kwargs) -> ScoutLLM:
    return ScoutLLM([("fake", FakeChatModel(*args, **kwargs))], retry_wait=wait_none())


class _Reply:
    def __init__(self, answer, schema):
        self.answer, self.schema = answer, schema

    def invoke(self, prompt, config=None):
        return self.answer(self.schema, prompt)

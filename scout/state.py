"""The typed state that travels through the graph.

Each node receives the whole state and returns only the fields it changed.
Fields marked `Annotated[list, add]` are APPENDED to; all others are REPLACED.
"""

from operator import add
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class Posting(TypedDict):
    """One job posting, reduced to the fields we use."""

    id: str  # JSearch job id
    title: str  # job title as advertised
    company: str  # hiring employer
    location: str  # place shown on the posting
    is_remote: bool  # True if JSearch marks it as remote
    posted_at: str | None  # ISO date, or None if not given
    description: str  # full posting text
    min_salary: float | None  # only when the posting states pay
    max_salary: float | None  # only when the posting states pay
    salary_period: str | None  # YEAR, MONTH, HOUR ... or None
    url: str  # link back to the posting, so numbers can be traced


class Excluded(TypedDict):
    """A posting we found but did not count."""

    title: str  # title of the excluded posting
    company: str  # its employer
    reason: str  # why it was excluded


class ExtractedFacts(TypedDict):
    """What the LLM pointed at in one posting."""

    posting_id: str  # which posting
    skills: list[str]  # skills, checked to be written in the posting
    pay_quote: str  # pay text copied from the posting, or "" (checked later in pay.py)


class Aliases(TypedDict):
    """Other names of one skill, suggested by the LLM."""

    name: str  # "CI/CD"
    aliases: list[str]  # ["continuous integration", "continuous delivery"]


class Batch(TypedDict):
    """The input of one `read_batch` node. Each copy of the node gets its own batch, not the whole state."""

    number: int  # 1, 2, 3 ... used in error messages
    postings: list[Posting]  # up to 40 postings


class Salary(TypedDict):
    """Pay stated by one posting, converted to a year in the brief's currency."""

    posting_id: str  # which posting
    quote: str  # the exact text or field values it came from
    source: str  # "field" (JSearch salary fields) or "text" (the posting text)
    low: int  # yearly minimum
    high: int  # yearly maximum
    value: int  # middle of low and high, used for the median
    stated_currency: str  # currency before conversion
    currency_assumed: bool  # True if the posting gave no currency
    stated_period: str  # year, month, week, day or hour
    period_assumed: bool  # True if the posting gave no period
    limit: str  # "up to", "at least" or "" for a full range or exact amount


class SearchPlan(TypedDict):
    """What to search for."""

    title_variants: list[str]  # job titles that mean the same role
    location: str  # place to search in
    country: str  # two-letter code, e.g. "in" or "us"
    date_posted: str  # all, today, 3days, week or month
    remote_only: bool  # True to ask only for remote jobs
    target_postings: int  # how many relevant postings we aim for


class ScoutState(TypedDict, total=False):
    # Request
    request_text: str  # exactly what the user typed
    wants_plan_review: bool  # True if the user wants to see the plan before we search
    role: str  # job role we understood
    location: str  # location we understood
    country: str  # two-letter country code
    seniority: str  # junior, senior ... or "" if not given
    work_mode: str  # remote, on-site, hybrid or "" if not given
    currency: str  # currency for salaries, e.g. INR

    # Clarify
    is_clear: bool  # latest verdict: specific enough to search?
    questions: list[str]  # questions waiting to be asked
    clarify_rounds: int  # how many times we paused (max 2)
    questions_asked: Annotated[list[str], add]  # every question asked
    answers_given: Annotated[list[str], add]  # every answer, in the same order

    # Search
    search_plan: SearchPlan  # current plan (replaced when broadened)
    plan_decision: str  # what the user said about the plan, only if they reviewed it
    messages: Annotated[list[AnyMessage], add_messages]  # tool calls and results
    postings: list[Posting]  # unique AND relevant postings
    excluded: list[Excluded]  # unique postings that do not match the role, and why
    searches_added: Annotated[list[str], add]  # planned searches the model skipped, so Python added them
    broaden_retries: int  # how many times we broadened (max 2)
    broaden_log: Annotated[list[str], add]  # what each broadening changed
    data_is_thin: bool  # True while we have fewer postings than the target
    credits_used: int  # JSearch credits spent in this run

    # Analysis and output
    batches: list[Batch]  # the postings in groups of 40
    extracted: Annotated[list[ExtractedFacts], add]  # skills and pay quotes; parallel batches each add theirs
    skill_aliases: Annotated[list[Aliases], add]  # other names of skills, from all batches
    skills_found: dict[str, list[str]]  # posting id -> the skills counted for it
    salaries: list[Salary]  # verified yearly salaries
    analysis: dict  # numbers computed in Python
    brief: dict  # the MarketBrief as plain data (this is the JSON output)
    brief_markdown: str  # the readable brief

    # Run notes
    assumptions: Annotated[list[str], add]  # guesses the user must know about
    errors: Annotated[list[str], add]  # problems we survived

"""Pydantic models the LLM must fill in. Field descriptions are part of the prompt."""

from typing import Literal

from pydantic import BaseModel, Field

DatePosted = Literal["all", "month", "week", "3days", "today"]


class ClarityCheck(BaseModel):
    """What we understood from the request, and whether it is enough to search."""

    role: str = Field(description="Job role, e.g. 'data analyst'. Best guess if unclear.")
    location: str = Field(
        description="Place, spelled as the user wrote it. Best guess if unclear, '' if none was given."
    )
    country: str = Field(description="Two-letter country code of the location, e.g. 'in' or 'us'.")
    seniority: str = Field(description="e.g. 'senior', or '' if not mentioned.")
    work_mode: Literal["remote", "on-site", "hybrid", ""] = Field(description="'' if not mentioned.")
    currency: str = Field(description="Currency code only if the user asked for one, otherwise ''.")
    is_clear: bool = Field(description="True if role and location are specific enough to search.")
    questions: list[str] = Field(description="1 to 3 short questions if unclear, otherwise empty.")
    best_guess: str = Field(
        description="If unclear: one sentence saying what you would assume. Otherwise ''."
    )


class PlannedSearch(BaseModel):
    """The part of the search plan the LLM writes."""

    title_variants: list[str] = Field(
        description="2 to 4 job titles employers use for this role, the most common first."
    )
    location: str = Field(description="Place to search in.")
    date_posted: DatePosted = Field(
        description="How recent the postings must be. Use 'all' unless the user asked for recent ones."
    )


# ---------- Analysis: what the LLM reads from a batch of postings ----------


class PostingFacts(BaseModel):
    posting: int = Field(description="The number of the posting, as shown in its heading.")
    skills: list[str] = Field(
        description="All hard skills, at most 30: tools, languages, methods, certificates. Spelled exactly as in the posting."
    )
    pay_quote: str = Field(
        description="The base pay copied character by character, with currency and period, or '' if not stated."
    )


class SkillAliases(BaseModel):
    name: str = Field(description="A skill, spelled as in the lists above.")
    aliases: list[str] = Field(description="1 to 4 other names for exactly the same skill.")


class BatchFacts(BaseModel):
    postings: list[PostingFacts] = Field(description="One entry for every posting in the batch.")
    other_names: list[SkillAliases] = Field(
        description="Only skills that employers also write another way, such as 'CI/CD' and 'continuous integration'."
    )


# ---------- Brief: what the LLM writes ----------


class InsightWording(BaseModel):
    key: str = Field(description="The key of the fact this sentence is about.")
    text: str = Field(description="One clear sentence for a client, using only the numbers of that fact.")


class BriefWording(BaseModel):
    summary: str = Field(description="2 to 3 sentences on the market for this role and location.")
    insights: list[InsightWording] = Field(description="One entry per fact.")
    job_title: str = Field(description="The job title to advertise, chosen from the titles listed.")


# ---------- Brief: the final output, assembled in Python ----------


class Insight(BaseModel):
    topic: Literal["demand", "compensation", "skills"]
    text: str
    confidence: Literal["High", "Medium", "Low"]
    evidence_count: int  # number of postings behind this insight


class Recommendations(BaseModel):
    job_title: str
    salary_band: str
    top_skills: list[str]


class HiringOutlook(BaseModel):
    rating: Literal["Favourable", "Competitive", "Hard to fill"]
    confidence: Literal["High", "Medium", "Low"]
    reason: str


class QuestionAnswer(BaseModel):
    question: str
    answer: str


class SearchMade(BaseModel):
    query: str
    country: str
    pages: int
    postings_found: int
    error: str | None


class RunNotes(BaseModel):
    request: str
    questions_and_answers: list[QuestionAnswer]
    plan_decision: str | None  # None if the user did not ask to review the plan
    postings_analysed: int
    postings_excluded: dict[str, int]  # reason -> number of postings
    pay_quotes_rejected: dict[str, int]  # reason -> number of quotes
    skill_counting: str  # how the skill numbers were made
    pay_outliers: list[str]  # salaries far from the median, kept in the data
    searches: list[SearchMade]  # every search, in the order it was made
    searches_added: list[str] = []  # those the guardrail added because the model skipped them
    searches_broadened: list[str]
    assumptions: list[str]
    problems: list[str]
    jsearch_credits_used: int


class SourcePosting(BaseModel):
    """A posting behind the numbers, so every figure can be checked."""

    title: str
    company: str
    location: str
    posted_at: str | None
    url: str
    skills: list[str]  # the skills counted for this posting
    pay_quote: str | None  # only if the pay was verified
    pay_source: Literal["field", "text"] | None
    yearly_pay: int | None  # in the currency of the brief


class MarketBrief(BaseModel):
    role: str
    location: str  # the place the user asked for
    area_searched: str  # wider than location if there were too few postings
    date: str
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    metrics: dict  # every number computed in Python
    run_notes: RunNotes
    sources: list[SourcePosting]

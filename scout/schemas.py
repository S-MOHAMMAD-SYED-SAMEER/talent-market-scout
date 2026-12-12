"""Pydantic models the LLM must fill in. Field descriptions are part of the prompt."""

from typing import Literal

from pydantic import BaseModel, Field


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
    date_posted: Literal["all", "month", "week", "3days", "today"] = Field(
        description="How recent the postings must be. Use 'all' unless the user asked for recent ones."
    )

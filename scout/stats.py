"""Counts, recency and salary statistics in plain Python. No LLM."""

from collections import Counter
from datetime import date, datetime
from statistics import median, quantiles

from scout import config
from scout.relevance import seniority_level
from scout.state import Posting, Salary


def remove_duplicates(postings: list[Posting]) -> list[Posting]:
    """Drop a posting if its id, or its title + company + location, was already seen."""
    seen_ids, seen_jobs, unique = set(), set(), []
    for posting in postings:
        job = tuple(posting[field].strip().lower() for field in ("title", "company", "location"))
        if posting["id"] in seen_ids or job in seen_jobs:
            continue
        if posting["id"]:
            seen_ids.add(posting["id"])
        seen_jobs.add(job)
        unique.append(posting)
    return unique


def percent(part: int, whole: int) -> int:
    return round(100 * part / whole) if whole else 0


def age_in_days(posting: Posting, today: date) -> int | None:
    """Days since the job was posted, or None if the date is missing or unreadable."""
    try:
        return max((today - datetime.fromisoformat(posting["posted_at"]).date()).days, 0)
    except (TypeError, ValueError):
        return None


def demand(postings: list[Posting], general_ids: set[str], today: date) -> dict:
    """How many postings, how recent, and who is hiring.

    `general_ids` are postings found by searches without a level word. Seniority is measured
    only on those: a search for "senior data analyst" would inflate the senior share.
    """
    employers = Counter(posting["company"] for posting in postings)
    ages = [age for posting in postings if (age := age_in_days(posting, today)) is not None]
    recent = sum(age <= config.RECENT_DAYS for age in ages)
    general = [posting for posting in postings if posting["id"] in general_ids]
    senior = sum(seniority_level(posting["title"]) == "senior" for posting in general)
    return {
        "postings": len(postings),
        "employers": len(employers),
        "top_employers": [{"name": name, "postings": n} for name, n in employers.most_common(5)],
        "postings_with_date": len(ages),
        "recent_postings": recent,
        "recent_share_percent": percent(recent, len(ages)),
        "median_age_days": round(median(ages)) if ages else None,
        "postings_from_general_searches": len(general),
        "senior_postings": senior,
        "senior_share_percent": percent(senior, len(general)),
    }


def compensation(salaries: list[Salary], postings: int, currency: str) -> dict:
    """Median and middle 50% of yearly pay. Empty (None) when there is too little data."""
    values = [salary["value"] for salary in salaries]
    p25 = p75 = None
    if len(values) >= config.MIN_SALARIES_FOR_RANGE:
        p25, _, p75 = (round(value) for value in quantiles(values, n=4, method="inclusive"))
    return {
        "currency": currency,
        "period": "year",
        "postings_with_pay": len(values),
        "disclosure_percent": percent(len(values), postings),
        "median": round(median(values)) if values else None,
        "p25": p25,
        "p75": p75,
    }


def confidence(evidence_count: int) -> str:
    """How far an insight can be trusted, from the number of postings behind it."""
    if evidence_count >= config.HIGH_CONFIDENCE:
        return "High"
    return "Medium" if evidence_count >= config.MEDIUM_CONFIDENCE else "Low"


def hiring_outlook(numbers: dict) -> tuple[str, str, str]:
    """(rating, confidence, one-line reason). Counts three signs that hiring is hard."""
    count = numbers["postings"]
    if count < config.MIN_POSTINGS:  # thin data can never show "many employers"
        reason = f"Tentative: based on only {count} postings, too few to judge, so this is the neutral default."
        return "Competitive", "Low", reason
    signs = [
        numbers["employers"] >= config.MANY_EMPLOYERS,
        numbers["recent_share_percent"] >= config.FRESH_SHARE,
        numbers["senior_share_percent"] >= config.SENIOR_SHARE,
    ]
    rating = {0: "Favourable", 1: "Favourable", 2: "Competitive", 3: "Hard to fill"}[sum(signs)]
    reason = (
        f"{numbers['employers']} employers are hiring for this profile, "
        f"{numbers['recent_share_percent']}% of dated postings are from the last {config.RECENT_DAYS} days, "
        f"and {numbers['senior_share_percent']}% of titles in the general searches ask for senior people."
    )
    return rating, confidence(count), reason

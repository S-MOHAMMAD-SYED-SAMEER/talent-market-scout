"""Decides in plain Python which postings count for the role, and says why others do not."""

import re

from scout.state import Excluded, Posting

# Different spellings of the same word or job.
SAME_AS = {
    "developer": "engineer", "programmer": "engineer", "nursing": "nurse",
    "sw": "software", "swe": "software engineer", "sde": "software engineer", "rn": "registered nurse",
    "ml": "machine learning", "ai": "artificial intelligence", "bi": "business intelligence",
    "hr": "human resources", "qa": "quality assurance",
}  # fmt: skip
# A backend engineer is a software engineer, but not every software engineer is a backend engineer.
SOFTWARE_AREAS = {"backend", "frontend", "fullstack"}

SENIOR = {"senior", "sr", "lead", "principal", "head", "director", "chief", "iii", "iv"}
JUNIOR = {"junior", "jr", "intern", "internship", "trainee", "fresher", "graduate", "entry"}


def title_words(title: str) -> set[str]:
    """'Sr. Full-Stack Developer' -> {'sr', 'fullstack', 'engineer'}"""
    text = re.sub(r"\b(back|front|full)[ -]?(end|stack)\b", r"\1\2", title.lower())
    found = re.findall(r"[a-z0-9+#]+", text)
    expanded = " ".join(SAME_AS.get(word, word) for word in found).split()
    return {word.rstrip("s") for word in expanded}  # engineers -> engineer


def is_same_job(title: str, wanted: str) -> bool:
    """True if `title` contains every word of `wanted` (ignoring seniority words).

    'Lead Data Analyst' is a 'data analyst'. 'Business Analyst' is not: 'data' is missing.
    """
    have = title_words(title)
    if have & SOFTWARE_AREAS:
        have = have | {"software"}
    need = title_words(wanted) - SENIOR - JUNIOR
    return bool(need) and need <= have


def keep_same_job_titles(suggested: list[str], role: str) -> list[str]:
    """The role first, then the LLM's suggestions that really are the same job."""
    titles = [role]
    for title in suggested:
        if is_same_job(title, role) and title.lower() not in [t.lower() for t in titles]:
            titles.append(title)
    return titles


# Job sites use the new city names, people often type the old ones.
NEW_CITY_NAMES = {
    "bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai",
    "calcutta": "kolkata", "nyc": "new york",
}  # fmt: skip


def is_in_place(posting: Posting, place: str) -> bool:
    """True if the posting's location names the place: 'Austin, TX' is in 'Austin, Texas'."""
    city = place.split(",")[0].strip().lower()
    shown = posting["location"].lower()
    return bool(city) and (city in shown or NEW_CITY_NAMES.get(city, city) in shown)


def seniority_level(text: str) -> str:
    """'senior', 'junior', or '' when the text does not say."""
    found = title_words(text)
    if found & SENIOR or {"staff", "engineer"} <= found:  # a staff nurse is not senior
        return "senior"
    return "junior" if found & JUNIOR else ""


def exclusion_reason(posting: Posting, titles: list[str], seniority: str) -> str:
    """Why this posting does not count, or '' if it does."""
    if not any(is_same_job(posting["title"], title) for title in titles):
        return "different job title"
    level = seniority_level(posting["title"])
    if seniority and level and level != (seniority_level(seniority) or "mid"):
        return f"{level} role, but the request was for {seniority}"
    return ""


def split_relevant(
    postings: list[Posting], titles: list[str], seniority: str
) -> tuple[list[Posting], list[Excluded]]:
    """Return (postings that count, postings that do not, with the reason)."""
    relevant, excluded = [], []
    for posting in postings:
        reason = exclusion_reason(posting, titles, seniority)
        if reason:
            excluded.append(Excluded(title=posting["title"], company=posting["company"], reason=reason))
        else:
            relevant.append(posting)
    return relevant, excluded

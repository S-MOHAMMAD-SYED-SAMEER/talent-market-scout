"""Every number is computed here, in plain Python. No LLM."""

import re
from collections import Counter

from scout.state import Posting


def words(text: str) -> set[str]:
    """Lower-case words of a text: 'Sr. Data-Analyst' -> {'sr', 'data', 'analyst'}."""
    return set(re.findall(r"[a-z0-9+#]+", text.lower()))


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


def is_relevant(posting: Posting, title_variants: list[str]) -> bool:
    """Relevant = the posting title contains every word of at least one planned title."""
    title_words = words(posting["title"])
    return any(words(variant) <= title_words for variant in title_variants if words(variant))


def top_employers(postings: list[Posting], limit: int = 5) -> list[tuple[str, int]]:
    """Employers with the most postings."""
    return Counter(posting["company"] for posting in postings).most_common(limit)

"""All settings and limits in one place. Secrets are read from .env only."""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = PROJECT_ROOT / "cache"
MEMORY_FILE = PROJECT_ROOT / "memory" / "preferences.db"  # remembered between runs

load_dotenv(PROJECT_ROOT / ".env")

# --- LLM ---
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
# The small model reads. The writer words the brief, once per run; with Claude it also plans the searches.
# The free tier of gemini-3.8-flash allows only 20 requests per day (Dec 2026).
GEMINI_SMALL, GEMINI_WRITER = "gemini-3.5-flash-lite", "gemini-3.8-flash"
CLAUDE_SMALL, CLAUDE_WRITER = "claude-haiku-5-5", "claude-sonnet-5-5"
# With provider gemini, may a failing run switch to Claude, which is never free?
ALLOW_CLAUDE_FALLBACK = os.getenv("ALLOW_CLAUDE_FALLBACK", "false").strip().lower() == "true"
# US dollars per million tokens (input, output), read on 2026-12-12. Gemini's free tier costs nothing.
PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.8-flash": (0.75, 3.75),  # doubles on 2027-01-01
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}
HAIKU_LONG_PROMPT, HAIKU_LONG_PRICE = 100_000, (0.50, 2.50)  # Haiku costs more for longer prompts
LLM_KEY_NAMES = {"gemini": "GOOGLE_API_KEY", "claude": "ANTHROPIC_API_KEY"}

# --- Human-in-the-loop ---
MAX_CLARIFY_ROUNDS = 2  # after this we continue with a recorded assumption

# --- Search limits (1 JSearch page = 1 credit, 200 free credits per month) ---
MIN_POSTINGS = 15  # "enough" unique relevant postings to analyse
MAX_BROADEN_RETRIES = 2
MAX_SEARCHES_PER_FETCH = 3
MAX_PAGES_PER_SEARCH = 2  # the first round always uses 1 page, to save credits
MAX_CREDITS_PER_RUN = 12

# --- Analysis ---
BATCH_SIZE = 40  # postings per LLM call
MAX_PARALLEL_CALLS = 4  # batches or searches running at the same time, to respect rate limits
RECENT_DAYS = 14  # "recent" means posted in the last 14 days
TOP_SKILLS = 5  # how many skills the brief recommends

# --- Hiring outlook: each limit reached is one sign that hiring is hard ---
MANY_EMPLOYERS = 15  # this many employers want the same profile
FRESH_SHARE = 50  # % of postings that are recent: demand is active now
SENIOR_SHARE = 50  # % of titles asking for senior people, who are scarcer
HIGH_CONFIDENCE = 30  # postings behind an insight
MEDIUM_CONFIDENCE = 10
MIN_SALARIES_FOR_RANGE = 4  # with fewer, a "middle 50%" means nothing
OUTLIER_FACTOR = 3  # pay above 3x the median, or below a third of it, is flagged

# --- Salary ---
# How many units of each currency one US dollar buys (European Central Bank; AED is fixed to USD).
RATES_DATE = "rates of 2026-12-11"
UNITS_PER_USD = {
    "USD": 1, "INR": 92.42, "GBP": 0.77177, "EUR": 0.92421,
    "CAD": 1.4348, "AUD": 1.5306, "SGD": 1.2961, "AED": 3.6725,
}  # fmt: skip
MIN_YEARLY_PAY_USD = 500  # anything outside these limits is not a salary
MAX_YEARLY_PAY_USD = 1_000_000
# Without a stated period, only amounts from here up can be yearly pay (other currencies: 15,000).
YEARLY_IF_ABOVE = {"INR": 200_000}


def missing_settings() -> list[str]:
    """Return the NAMES of required settings that are empty (never the values)."""
    if LLM_PROVIDER not in LLM_KEY_NAMES:
        return ["LLM_PROVIDER (must be 'gemini' or 'claude')"]
    required = ["RAPIDAPI_KEY", LLM_KEY_NAMES[LLM_PROVIDER]]
    return [name for name in required if not os.getenv(name, "").strip()]

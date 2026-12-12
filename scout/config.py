"""All settings and limits in one place. Secrets are read from .env only."""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = PROJECT_ROOT / "cache"

load_dotenv(PROJECT_ROOT / ".env")

# --- LLM ---
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
# gemini-3.8-flash also works, but its free tier allows only 20 requests per day (Dec 2026).
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
CLAUDE_MODEL = "claude-sonnet-5-5"

# --- Human-in-the-loop ---
MAX_CLARIFY_ROUNDS = 2  # after this we continue with a recorded assumption

# --- Search limits (1 JSearch page = 1 credit, 200 free credits per month) ---
MIN_POSTINGS = 15  # "enough" unique relevant postings to analyse
MAX_BROADEN_RETRIES = 2
MAX_SEARCHES_PER_FETCH = 3
MAX_PAGES_PER_SEARCH = 2
MAX_CREDITS_PER_RUN = 12


def missing_settings() -> list[str]:
    """Return the NAMES of required settings that are empty (never the values)."""
    llm_key_names = {"gemini": "GOOGLE_API_KEY", "claude": "ANTHROPIC_API_KEY"}
    if LLM_PROVIDER not in llm_key_names:
        return ["LLM_PROVIDER (must be 'gemini' or 'claude')"]
    required = ["RAPIDAPI_KEY", llm_key_names[LLM_PROVIDER]]
    return [name for name in required if not os.getenv(name, "").strip()]

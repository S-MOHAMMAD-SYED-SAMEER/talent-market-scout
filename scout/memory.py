"""Long-term memory: the user's currency, kept on disk between runs in a LangGraph Store.

The checkpointer remembers ONE run. The store remembers things ACROSS runs.
"""

import re
import sqlite3
from functools import cache
from pathlib import Path

from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.sqlite import SqliteStore

PREFERENCES = ("preferences",)  # a namespace works like a folder in the store

# How people write each currency. "$" and "dollar" fit several countries.
DOLLAR = r"\$|\bdollars?\b"
WRITTEN_AS = {
    "USD": rf"\busd\b|{DOLLAR}", "CAD": rf"\bcad\b|{DOLLAR}", "AUD": rf"\baud\b|{DOLLAR}", "SGD": rf"\bsgd\b|{DOLLAR}",
    "INR": r"\binr\b|₹|\brs\b|\brupees?\b", "GBP": r"\bgbp\b|£|\bpounds?\b", "EUR": r"\beur\b|€|\beuros?\b",
    "AED": r"\baed\b|\bdirhams?\b",
}  # fmt: skip


@cache  # one connection per file, shared by all runs of this program
def open_store(path: Path) -> BaseStore:
    """The store on disk. If the file cannot be used, memory lasts only until the program closes."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        store = SqliteStore(sqlite3.connect(path, check_same_thread=False, isolation_level=None))
        store.setup()  # creates the tables the first time
        return store
    except (OSError, sqlite3.Error):
        return InMemoryStore()


def remembered_currency(store: BaseStore) -> str:
    item = store.get(PREFERENCES, "currency")
    return item.value["code"] if item else ""


def remember_currency(store: BaseStore, code: str) -> None:
    store.put(PREFERENCES, "currency", {"code": code})


def forget_currency(store: BaseStore) -> None:
    store.delete(PREFERENCES, "currency")


def is_written_in(code: str, text: str) -> bool:
    """True if the user really wrote this currency. The LLM may also guess one from the country."""
    return code in WRITTEN_AS and re.search(WRITTEN_AS[code], text, re.IGNORECASE) is not None

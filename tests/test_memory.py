"""The currency preference: remembered across runs, but only if the user really wrote it."""

import pytest
from langgraph.store.memory import InMemoryStore
from streamlit.testing.v1 import AppTest

from scout import config, memory
from scout.runner import ScoutRun
from tests.conftest import clear_check, fake_jobs, fake_llm
from tests.test_app import APP


@pytest.fixture
def run_with(make_client):
    """Complete one run and return its brief."""

    def complete(store, request, **details) -> dict:
        client, _ = make_client(fake_jobs("Software Engineer", 20))
        run = ScoutRun(fake_llm([clear_check(**details)]), client, store)
        assert run.start(request, lambda step: None) is None
        return run.brief

    return complete


def shown_in(brief) -> tuple[str, str]:
    note = next(note for note in brief["run_notes"]["assumptions"] if note.startswith("Salaries are shown in"))
    return brief["metrics"]["compensation"]["currency"], note


def test_requested_currency_is_remembered_after_a_restart(run_with, tmp_path):
    path = tmp_path / "prefs.db"
    first = run_with(memory.open_store(path), "Software Engineer, Austin, in INR", currency="INR")
    assert shown_in(first) == ("INR", "Salaries are shown in INR, as requested. This is remembered for later runs")

    memory.open_store.cache_clear()  # like starting the program again: the file is opened anew
    second = run_with(memory.open_store(path), "Software Engineer, Austin")
    assert shown_in(second) == ("INR", "Salaries are shown in INR, remembered from an earlier request")


def test_request_wins_over_memory_and_replaces_it(run_with):
    store = InMemoryStore()
    memory.remember_currency(store, "INR")
    assert shown_in(run_with(store, "Software Engineer, Austin, in euros", currency="EUR"))[0] == "EUR"
    assert memory.remembered_currency(store) == "EUR"


def test_currency_guessed_by_the_llm_is_not_remembered(run_with):
    store = InMemoryStore()
    brief = run_with(store, "Software Engineer, Austin", currency="GBP")
    assert shown_in(brief) == ("USD", "Salaries are shown in USD, based on the country")
    assert memory.remembered_currency(store) == ""


def test_unsupported_currency_is_named_and_not_remembered(run_with):
    store = InMemoryStore()
    brief = run_with(store, "Software Engineer, Austin, in yen", currency="JPY")
    assert shown_in(brief) == ("USD", "Salaries are shown in USD, based on the country (JPY is not supported)")
    assert memory.remembered_currency(store) == ""


def test_forget():
    store = InMemoryStore()
    memory.remember_currency(store, "EUR")
    memory.forget_currency(store)
    assert memory.remembered_currency(store) == ""


def test_broken_memory_file_does_not_stop_the_agent(run_with, tmp_path):
    path = tmp_path / "prefs.db"
    path.write_text("this is not a database, " * 100)
    assert shown_in(run_with(memory.open_store(path), "Software Engineer, Austin"))[0] == "USD"


@pytest.mark.parametrize(
    "code, text, expected",
    [
        ("USD", "Data Analyst, Pune, pay in dollars", True),
        ("INR", "Nurse, London, show \u20b9", True),
        ("INR", "Nurse, Bangalore", False),
        ("INR", "Offers manager, Mumbai", False),  # "rs" inside a word is not rupees
        ("JPY", "in JPY", False),
    ],
)
def test_is_written_in(code, text, expected):
    assert memory.is_written_in(code, text) is expected


def test_web_page_shows_and_forgets_the_currency(monkeypatch):
    monkeypatch.setattr(config, "missing_settings", lambda: [])
    store = memory.open_store(config.MEMORY_FILE)
    memory.remember_currency(store, "EUR")
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert "EUR" in app.caption[0].value

    app.button[1].click().run()
    assert not app.exception
    assert memory.remembered_currency(store) == ""
    assert len(app.button) == 1

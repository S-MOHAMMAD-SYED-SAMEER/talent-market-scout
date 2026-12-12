"""The web page, driven by Streamlit's own test tool. No browser, no network."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from scout import config, runner
from scout.runner import ScoutRun
from tests.conftest import clear_check, fake_jobs, fake_llm, unclear_check

APP = str(Path(__file__).parent.parent / "app.py")


@pytest.fixture
def open_app(monkeypatch, make_client):
    """Open the page with a fake LLM and a fake JSearch server behind it."""

    def open_with(*clarity) -> tuple[AppTest, list[ScoutRun]]:
        runs = []

        def fake_new_run(offline=False):
            client, _ = make_client(fake_jobs("Software Engineer", 20))
            runs.append(ScoutRun(fake_llm(list(clarity)), client))
            return runs[-1]

        monkeypatch.setattr(runner, "new_run", fake_new_run)
        monkeypatch.setattr(config, "missing_settings", lambda: [])
        return AppTest.from_file(APP, default_timeout=30).run(), runs

    return open_with


def submit_request(app: AppTest, text: str) -> AppTest:
    app.text_input[0].set_value(text)
    return app.button[0].click().run()


def page_text(app: AppTest) -> str:
    return "\n".join(element.value for element in app.markdown)


def test_clear_request_shows_the_brief(open_app):
    app, _ = open_app(clear_check())
    submit_request(app, "Software Engineer, Austin")

    assert not app.exception
    assert "# Talent market brief: Software Engineer, Austin, Texas" in page_text(app)
    assert len(app.get("download_button")) == 1


def test_pause_shows_questions_and_continue_resumes_the_same_run(open_app):
    app, runs = open_app(unclear_check(), clear_check())
    submit_request(app, "Engineer, Texas")

    questions = unclear_check().questions
    assert [field.label for field in app.text_input[1:]] == questions
    assert "Talent market brief" not in page_text(app)

    app.text_input[1].set_value("Software engineer")
    app.text_input[2].set_value("Austin, Texas")
    app.button[1].click().run()

    assert not app.exception
    assert len(runs) == 1  # Continue did not start a second run
    assert runs[0].brief["run_notes"]["questions_and_answers"] == [
        {"question": questions[0], "answer": "Software engineer"},
        {"question": questions[1], "answer": "Austin, Texas"},
    ]
    assert "Talent market brief" in page_text(app)


def test_second_round_of_questions_starts_empty(open_app):
    app, runs = open_app(unclear_check(), unclear_check(), clear_check())
    submit_request(app, "Engineer, Texas")
    app.text_input[1].set_value("not sure")
    app.button[1].click().run()

    assert runs[0].pauses == 2
    assert [field.value for field in app.text_input[1:]] == ["", ""]


def test_plan_can_be_edited_before_the_search(open_app):
    app, runs = open_app(clear_check())
    app.checkbox[1].check()
    submit_request(app, "Software Engineer, Austin")
    assert app.text_area[0].value == "software engineer"
    assert "Talent market brief" not in page_text(app)

    app.text_area[0].set_value("software engineer\njava developer")
    app.button[1].click().run()
    assert not app.exception
    assert "titles: software engineer, java developer" in runs[0].brief["run_notes"]["plan_decision"]
    assert "Talent market brief" in page_text(app)


def test_empty_request_starts_nothing(open_app):
    app, runs = open_app(clear_check())
    submit_request(app, "   ")
    assert runs == []
    assert app.warning[0].value == "Please enter a role and a location."


def test_llm_outage_shows_a_message(open_app):
    app, _ = open_app()  # no scripted answers: every LLM call fails
    submit_request(app, "Software Engineer, Austin")
    assert not app.exception
    assert "No LLM is available" in app.error[0].value


def test_missing_settings_are_named(open_app, monkeypatch):
    app, _ = open_app()
    monkeypatch.setattr(config, "missing_settings", lambda: ["RAPIDAPI_KEY"])
    app.run()
    assert "RAPIDAPI_KEY" in app.error[0].value

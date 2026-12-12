"""Start, pause and resume through ScoutRun, and the saved files."""

import json
import time

from scout import config
from scout.__main__ import ask_about_plan
from scout.runner import ScoutRun, save_brief
from tests.conftest import clear_check, fake_jobs, fake_llm, unclear_check


def test_pause_resume_and_save(make_client, tmp_path):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    run = ScoutRun(fake_llm([unclear_check(), clear_check()]), client)
    steps = []

    assert run.start("Engineer, Texas", steps.append) == {"questions": unclear_check().questions}
    assert steps == ["intake", "check_clarity"]
    assert run.resume(["Software engineer", "Austin, Texas"], steps.append) is None
    assert steps[-1] == "render"

    files = save_brief(run.brief, run.markdown, tmp_path / "samples")
    assert [file.name for file in files] == [
        "software-engineer-austin-texas.json",
        "software-engineer-austin-texas.md",
        "software-engineer-austin-texas-questions.md",
    ]
    assert json.loads(files[0].read_text(encoding="utf-8")) == run.brief
    assert "**Answer:** Austin, Texas" in files[2].read_text(encoding="utf-8")


def test_clear_request_says_no_questions_were_asked(make_client, tmp_path):
    client, _ = make_client(fake_jobs("Software Engineer", 20))
    run = ScoutRun(fake_llm([clear_check()]), client)
    run.start("Software Engineer, Austin", lambda step: None)
    questions_file = save_brief(run.brief, run.markdown, tmp_path)[2]
    assert "asked no questions" in questions_file.read_text(encoding="utf-8")


def test_plan_review_on_the_command_line(monkeypatch):
    plan = {"title_variants": ["data analyst", "bi analyst"], "location": "Pune", "country": "in", "date_posted": "all"}
    typed = iter(["", "Mumbai", "week"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(typed))
    assert ask_about_plan(plan) == {
        "title_variants": ["data analyst", "bi analyst"], "location": "Mumbai", "date_posted": "week",
    }  # fmt: skip


def test_no_more_than_four_batches_at_once(make_client):
    client, _ = make_client(fake_jobs("Software Engineer", 250))  # 7 batches
    llm = fake_llm([clear_check()])
    read_batch = llm.models[0][1].read_batch
    running, most = [], []

    def slow_read(prompt):
        running.append(1)
        most.append(len(running))
        time.sleep(0.05)
        running.pop()
        return read_batch(prompt)

    llm.models[0][1].read_batch = slow_read
    ScoutRun(llm, client).start("Software Engineer, Austin", lambda step: None)
    assert len(most) == 7
    assert 1 < max(most) <= config.MAX_PARALLEL_CALLS

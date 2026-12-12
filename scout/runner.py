"""One run of the agent: start, pause, resume. Used by the command line and the web page."""

import json
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path

from langgraph.store.base import BaseStore
from langgraph.types import Command

from scout import config, memory
from scout.graph import build_graph
from scout.jsearch import JSearchClient
from scout.llm import ScoutLLM, get_llm


PLAN_HINT = (
    f"The first title names the role. The first {config.MAX_SEARCHES_PER_FETCH} titles are searched first. "
    f"With under {config.MIN_POSTINGS} relevant postings, the agent broadens the plan by itself. "
    f"A run never uses more than {config.MAX_CREDITS_PER_RUN} JSearch credits."
)


class ScoutRun:
    """Keeps the graph and its thread_id together, so a paused run can be resumed."""

    def __init__(self, llm: ScoutLLM, client: JSearchClient, store: BaseStore | None = None):
        self.llm = llm
        self.client = client
        self.graph = build_graph(llm, client, store)
        self.thread = {
            "configurable": {"thread_id": str(uuid.uuid4())},  # names the saved run
            "max_concurrency": config.MAX_PARALLEL_CALLS,
        }
        self.pauses = 0  # how many times this run has stopped for the user

    def start(self, request: str, on_step: Callable[[str], None], review_plan: bool = False) -> dict | None:
        """Run until the end or a pause.

        Returns what the pause asks for, {"questions": [...]} or {"plan": {...}}, or None when finished.
        """
        return self._run({"request_text": request, "wants_plan_review": review_plan}, on_step)

    def resume(self, reply: list[str] | dict, on_step: Callable[[str], None]) -> dict | None:
        """Continue the paused run: same thread_id + Command(resume=...).

        The reply is the list of answers, or the approved plan.
        """
        return self._run(Command(resume=reply), on_step)

    def _run(self, graph_input, on_step: Callable[[str], None]) -> dict | None:
        for update in self.graph.stream(graph_input, self.thread, stream_mode="updates"):
            if "__interrupt__" in update:
                self.pauses += 1
                return update["__interrupt__"][0].value
            for node_name in update:
                on_step(node_name)
        return None

    @property
    def brief(self) -> dict:
        return self.graph.get_state(self.thread).values["brief"]

    @property
    def markdown(self) -> str:
        return self.graph.get_state(self.thread).values["brief_markdown"]


def new_run(offline: bool = False) -> ScoutRun:
    """A fresh run with the real LLM, the real JSearch client and the memory on disk."""
    client = JSearchClient(api_key=os.environ["RAPIDAPI_KEY"].strip(), offline=offline)
    return ScoutRun(get_llm(), client, memory.open_store(config.MEMORY_FILE))


def file_name(brief: dict) -> str:
    """'Data Analyst' in 'Bangalore' -> 'data-analyst-bangalore'"""
    return re.sub(r"[^a-z0-9]+", "-", f"{brief['role']} {brief['location']}".lower()).strip("-")


def to_json(brief: dict) -> str:
    return json.dumps(brief, indent=2, ensure_ascii=False)


def questions_markdown(brief: dict) -> str:
    """The request with the questions asked and the answers given."""
    notes = brief["run_notes"]
    lines = [f"# Request: {notes['request']}", ""]
    for number, pair in enumerate(notes["questions_and_answers"], start=1):
        lines += [f"{number}. **Question:** {pair['question']}", f"   **Answer:** {pair['answer']}"]
    if not notes["questions_and_answers"]:
        lines.append("The agent asked no questions, because the request was clear.")
    if notes["plan_decision"]:
        lines += ["", f"**Search plan shown to the user:** {notes['plan_decision']}"]
    return "\n".join(lines) + "\n"


def save_brief(brief: dict, markdown: str, folder: Path) -> list[Path]:
    """Write the brief as JSON and Markdown, plus the questions and answers."""
    folder.mkdir(parents=True, exist_ok=True)
    contents = {
        f"{file_name(brief)}.json": to_json(brief) + "\n",
        f"{file_name(brief)}.md": markdown + "\n",
        f"{file_name(brief)}-questions.md": questions_markdown(brief),
    }
    for name, text in contents.items():
        (folder / name).write_text(text, encoding="utf-8")
    return [folder / name for name in contents]

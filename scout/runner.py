"""One run of the agent: start, pause, resume. Used by the command line and the web page."""

import json
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path

from langgraph.types import Command

from scout.graph import build_graph
from scout.jsearch import JSearchClient
from scout.llm import ScoutLLM, get_llm


class ScoutRun:
    """Keeps the graph and its thread_id together, so a paused run can be resumed."""

    def __init__(self, llm: ScoutLLM, client: JSearchClient):
        self.llm = llm
        self.client = client
        self.graph = build_graph(llm, client)
        self.thread = {"configurable": {"thread_id": str(uuid.uuid4())}}  # names the saved run
        self.pauses = 0  # how many times this run has stopped to ask questions

    def start(self, request: str, on_step: Callable[[str], None]) -> list[str]:
        """Run until the end or the pause. Returns the questions, or [] when finished."""
        return self._run({"request_text": request}, on_step)

    def resume(self, answers: list[str], on_step: Callable[[str], None]) -> list[str]:
        """Continue the paused run: same thread_id + Command(resume=...)."""
        return self._run(Command(resume=answers), on_step)

    def _run(self, graph_input, on_step: Callable[[str], None]) -> list[str]:
        for update in self.graph.stream(graph_input, self.thread, stream_mode="updates"):
            if "__interrupt__" in update:
                self.pauses += 1
                return update["__interrupt__"][0].value["questions"]
            for node_name in update:
                on_step(node_name)
        return []

    @property
    def brief(self) -> dict:
        return self.graph.get_state(self.thread).values["brief"]

    @property
    def markdown(self) -> str:
        return self.graph.get_state(self.thread).values["brief_markdown"]


def new_run(offline: bool = False) -> ScoutRun:
    """A fresh run with the real LLM and the real JSearch client."""
    client = JSearchClient(api_key=os.environ["RAPIDAPI_KEY"].strip(), offline=offline)
    return ScoutRun(get_llm(), client)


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

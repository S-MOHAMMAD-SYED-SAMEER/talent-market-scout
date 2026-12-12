"""Command line: python -m scout "Engineer, Texas" [--offline]"""

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path

from langgraph.types import Command

from scout import config
from scout.graph import build_graph
from scout.jsearch import JSearchClient
from scout.llm import LLMUnavailable, get_llm


def run_until_pause(graph, graph_input, thread: dict) -> list[str]:
    """Run the graph, print each step, and return the questions if it paused."""
    for update in graph.stream(graph_input, thread, stream_mode="updates"):
        if "__interrupt__" in update:
            return update["__interrupt__"][0].value["questions"]
        for node_name in update:
            print(f"  [{node_name}]")
    return []


def ask_user(questions: list[str]) -> list[str]:
    print("\nI need a little more detail:")
    return [input(f"  {question}\n  > ").strip() or "(no answer)" for question in questions]


def save_brief(brief: dict, markdown: str, folder: Path) -> Path:
    """Write <role>-<location>.json and .md, and return the path without its ending."""
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-z0-9]+", "-", f"{brief['role']} {brief['location']}".lower()).strip("-")
    (folder / f"{name}.json").write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / f"{name}.md").write_text(markdown + "\n", encoding="utf-8")
    return folder / name


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # job titles may contain any character
    parser = argparse.ArgumentParser(prog="python -m scout", description="Talent Market Scout")
    parser.add_argument("request", help='for example "Data Analyst, Bangalore"')
    parser.add_argument("--offline", action="store_true", help="use cached searches only (0 credits)")
    parser.add_argument("--output", type=Path, default=Path("output"), help="folder for the brief files")
    args = parser.parse_args()

    missing = config.missing_settings()
    if missing:
        print("Please fill in these settings in .env:", ", ".join(missing))
        return 1

    client = JSearchClient(api_key=os.environ["RAPIDAPI_KEY"].strip(), offline=args.offline)
    llm = get_llm()
    graph = build_graph(llm, client)
    thread = {"configurable": {"thread_id": str(uuid.uuid4())}}  # names the saved run

    print(f"Running with {config.LLM_PROVIDER}{' (offline)' if args.offline else ''}")
    try:
        questions = run_until_pause(graph, {"request_text": args.request}, thread)
        while questions:
            answers = ask_user(questions)
            # Same thread_id + Command(resume=...) continues the paused run.
            questions = run_until_pause(graph, Command(resume=answers), thread)
    except LLMUnavailable as error:
        print(f"\nThe run stopped because no LLM is available: {error}")
        return 1

    result = graph.get_state(thread).values
    print("\n" + result["brief_markdown"])
    saved = save_brief(result["brief"], result["brief_markdown"], args.output)
    print(f"\nSaved: {saved}.json and {saved}.md")
    remaining = client.quota_remaining if client.quota_remaining is not None else "unknown (no live call)"
    print(f"JSearch credits used in this run: {client.credits_used} | left this month: {remaining}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

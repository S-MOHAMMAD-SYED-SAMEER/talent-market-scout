"""Command line: python -m scout "Engineer, Texas" [--offline]"""

import argparse
import sys
from pathlib import Path
from typing import get_args

from scout import config, memory, runner
from scout.llm import LLMUnavailable
from scout.schemas import DatePosted


def print_step(node_name: str) -> None:
    print(f"  [{node_name}]")


def ask_user(questions: list[str]) -> list[str]:
    print("\nI need a little more detail:")
    return [input(f"  {question}\n  > ").strip() or "(no answer)" for question in questions]


def ask_about_plan(plan: dict) -> dict:
    """Enter keeps a value, anything else replaces it."""
    print(f"\nSearch plan. Press Enter to keep a value, or type a new one. {runner.PLAN_HINT}")
    titles = input(f"  Job titles, separated by commas [{', '.join(plan['title_variants'])}]\n  > ")
    return {
        "title_variants": titles.split(",") if titles.strip() else plan["title_variants"],
        "location": input(f"  Location in country '{plan['country']}' [{plan['location']}]\n  > ") or plan["location"],
        "date_posted": input(f"  Posted: {', '.join(get_args(DatePosted))} [{plan['date_posted']}]\n  > ").strip()
        or plan["date_posted"],
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # job titles may contain any character
    parser = argparse.ArgumentParser(prog="python -m scout", description="Talent Market Scout")
    parser.add_argument("request", help='for example "Data Analyst, Bangalore"')
    parser.add_argument("--offline", action="store_true", help="use cached searches only (0 credits)")
    parser.add_argument("--review-plan", action="store_true", help="approve or edit the search plan before searching")
    parser.add_argument("--forget-currency", action="store_true", help="delete the remembered currency first")
    parser.add_argument("--output", type=Path, default=Path("output"), help="folder for the brief files")
    args = parser.parse_args()

    missing = config.missing_settings()
    if missing:
        print("Please fill in these settings in .env:", ", ".join(missing))
        return 1

    print(f"Running with {config.LLM_PROVIDER}{' (offline)' if args.offline else ''}")
    if args.forget_currency:
        memory.forget_currency(memory.open_store(config.MEMORY_FILE))
    run = runner.new_run(args.offline)
    try:
        pause = run.start(args.request, print_step, args.review_plan)
        while pause:
            reply = ask_about_plan(pause["plan"]) if "plan" in pause else ask_user(pause["questions"])
            pause = run.resume(reply, print_step)
    except LLMUnavailable as error:
        print(f"\nThe run stopped because no LLM is available: {error}\n{run.llm.usage.report()}")
        return 1

    print("\n" + run.markdown)
    files = runner.save_brief(run.brief, run.markdown, args.output)
    print("\nSaved:", ", ".join(str(file) for file in files))
    remaining = run.client.quota_remaining
    left = "unknown (no live call)" if remaining is None else remaining
    print(f"JSearch credits used in this run: {run.client.credits_used} | left this month: {left}")
    print(run.llm.usage.report())
    return 0


if __name__ == "__main__":
    sys.exit(main())

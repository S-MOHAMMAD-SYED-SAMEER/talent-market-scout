"""Command line: python -m scout "Engineer, Texas" [--offline]"""

import argparse
import sys
from pathlib import Path

from scout import config, runner
from scout.llm import LLMUnavailable


def print_step(node_name: str) -> None:
    print(f"  [{node_name}]")


def ask_user(questions: list[str]) -> list[str]:
    print("\nI need a little more detail:")
    return [input(f"  {question}\n  > ").strip() or "(no answer)" for question in questions]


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

    print(f"Running with {config.LLM_PROVIDER}{' (offline)' if args.offline else ''}")
    run = runner.new_run(args.offline)
    try:
        questions = run.start(args.request, print_step)
        while questions:
            questions = run.resume(ask_user(questions), print_step)
    except LLMUnavailable as error:
        print(f"\nThe run stopped because no LLM is available: {error}")
        return 1

    print("\n" + run.markdown)
    files = runner.save_brief(run.brief, run.markdown, args.output)
    print("\nSaved:", ", ".join(str(file) for file in files))
    remaining = run.client.quota_remaining
    left = "unknown (no live call)" if remaining is None else remaining
    print(f"JSearch credits used in this run: {run.client.credits_used} | left this month: {left}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

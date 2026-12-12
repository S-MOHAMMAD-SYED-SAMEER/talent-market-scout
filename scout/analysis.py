"""Nodes that turn postings into numbers: the LLM reads, Python checks and counts."""

from collections import Counter
from datetime import date

from langchain_core.messages import ToolMessage

from scout import config, pay, prompts, skills, stats
from scout.llm import LLMUnavailable, ScoutLLM
from scout.relevance import is_in_place, seniority_level
from scout.schemas import BatchFacts
from scout.state import Batch, ExtractedFacts, Posting, ScoutState


def split_batches(state: ScoutState) -> dict:
    """Small groups, so each LLM call stays well inside the context window."""
    postings, size = state["postings"], config.BATCH_SIZE
    groups = [postings[start : start + size] for start in range(0, len(postings), size)]
    return {"batches": [Batch(number=number, postings=group) for number, group in enumerate(groups, start=1)]}


def read_batch(batch: Batch, llm: ScoutLLM) -> dict:
    """Runs once per batch, side by side. The LLM lists skills and copies the pay text."""
    number, total = batch["number"], len(batch["postings"])
    try:
        facts = extract_facts(batch["postings"], llm)
    except LLMUnavailable as error:  # the other batches still count
        return {"errors": [f"Batch {number} could not be read: {error}"]}
    if len(facts) < total:
        return {"extracted": facts, "errors": [f"Batch {number}: the model skipped {total - len(facts)} of {total} postings"]}
    return {"extracted": facts}


def extract_facts(postings: list[Posting], llm: ScoutLLM) -> list[ExtractedFacts]:
    """One LLM call. Short numbers stand in for the long JSearch ids."""
    by_number = dict(enumerate(postings, start=1))
    text = "\n\n".join(
        f"### Posting {number}\nTitle: {posting['title']}\n{posting['description']}"
        for number, posting in by_number.items()
    )
    reply = llm.ask(BatchFacts, prompts.EXTRACT.format(count=len(postings), postings=text))

    facts = []
    for item in reply.postings:
        posting = by_number.pop(item.posting, None)  # pop: an unknown or repeated number is ignored
        if posting:
            real_skills = [skill for skill in item.skills if skills.is_in_posting(skill, posting)]
            facts.append(ExtractedFacts(posting_id=posting["id"], skills=real_skills, pay_quote=item.pay_quote))
    return facts


def found_by_general_searches(state: ScoutState) -> set[str]:
    """Ids of postings found by searches that did not ask for a level such as 'senior'."""
    results = [m.artifact for m in state["messages"] if isinstance(m, ToolMessage) and m.artifact]
    return {
        posting["id"]
        for result in results
        if not seniority_level(result["search"]["query"])
        for posting in result["postings"]
    }


def merge(state: ScoutState) -> dict:
    """Combine all batches and compute every number in the brief."""
    postings, currency = state["postings"], state["currency"]
    extracted = {facts["posting_id"]: facts for facts in state["extracted"]}

    salaries, rejected = [], Counter()
    for posting in postings:
        quote = extracted[posting["id"]]["pay_quote"] if posting["id"] in extracted else ""
        try:
            salary = pay.salary_for(posting, quote, state["country"], currency)
        except pay.PayRejected as reason:
            rejected[str(reason)] += 1
            continue
        if salary:
            salaries.append(salary)

    compensation = stats.compensation(salaries, len(postings), currency)
    skills_per_posting = [facts["skills"] for facts in extracted.values()]
    ranked_skills = skills.count_skills(skills_per_posting)
    top_skills = [skill for skill, _ in ranked_skills[: config.TOP_SKILLS]]
    assumptions = [
        "The postings are a sample: each search returns the first 10 to 20 results, not every open job",
        *pay.conversion_notes(salaries, currency),
    ]
    if state["data_is_thin"]:
        assumptions.append(
            f"Thin data: only {len(postings)} relevant postings after broadening the search "
            f"{state['broaden_retries']} time(s) (target {config.MIN_POSTINGS}); directional only"
        )
    return {
        "salaries": salaries,
        "analysis": {
            "area_searched": state["search_plan"]["location"],
            "postings_in_location": sum(is_in_place(posting, state["location"]) for posting in postings),
            "postings_anywhere": sum(posting["location"].strip().lower() == "anywhere" for posting in postings),
            "demand": stats.demand(postings, found_by_general_searches(state), date.today()),
            "compensation": compensation,
            "pay_outliers": pay.outlier_notes(salaries, compensation["median"], currency),
            "skills": [{"skill": skill, "postings": count} for skill, count in ranked_skills[:15]],
            "postings_read_for_skills": len(extracted),
            "postings_with_top_skills": skills.count_postings_with_any(skills_per_posting, top_skills),
            "pay_quotes_rejected": dict(rejected),
        },
        "assumptions": assumptions,
    }

"""Nodes that turn postings into numbers: the LLM reads, Python checks and counts."""

from collections import Counter
from datetime import date

from langchain_core.messages import ToolMessage

from scout import config, pay, prompts, skills, stats
from scout.llm import LLMUnavailable, ScoutLLM
from scout.relevance import is_in_place, seniority_level
from scout.schemas import BatchFacts
from scout.state import Aliases, Batch, ExtractedFacts, Posting, ScoutState


def split_batches(state: ScoutState) -> dict:
    """Small groups, so each LLM call stays well inside the context window."""
    postings, size = state["postings"], config.BATCH_SIZE
    groups = [postings[start : start + size] for start in range(0, len(postings), size)]
    return {"batches": [Batch(number=number, postings=group) for number, group in enumerate(groups, start=1)]}


def read_batch(batch: Batch, llm: ScoutLLM) -> dict:
    """Runs once per batch, side by side. The LLM lists skills and copies the pay text."""
    number, total = batch["number"], len(batch["postings"])
    try:
        facts, aliases = extract_facts(batch["postings"], llm)
    except LLMUnavailable as error:  # the other batches still count
        return {"errors": [f"Batch {number} could not be read: {error}"]}
    skipped = total - len(facts)
    errors = [f"Batch {number}: the model skipped {skipped} of {total} postings"] if skipped else []
    return {"extracted": facts, "skill_aliases": aliases, "errors": errors}


def extract_facts(postings: list[Posting], llm: ScoutLLM) -> tuple[list[ExtractedFacts], list[Aliases]]:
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
            real_skills = [skill for skill in item.skills if skills.find_written(skill, skills.full_text(posting))]
            facts.append(ExtractedFacts(posting_id=posting["id"], skills=real_skills, pay_quote=item.pay_quote))
    return facts, [Aliases(name=item.name, aliases=item.aliases) for item in reply.other_names]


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
    listed = {posting_id: facts["skills"] for posting_id, facts in extracted.items()}
    skills_found = skills.find_skills(postings, listed, state.get("skill_aliases", []))
    ranked_skills = skills.count_skills(skills_found, listed)
    top_skills = {skill for skill, _ in ranked_skills[: config.TOP_SKILLS]}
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
        "skills_found": skills_found,
        "analysis": {
            "area_searched": state["search_plan"]["location"],
            "postings_in_location": sum(is_in_place(posting, state["location"]) for posting in postings),
            "postings_anywhere": sum(posting["location"].strip().lower() == "anywhere" for posting in postings),
            "demand": stats.demand(postings, found_by_general_searches(state), date.today()),
            "compensation": compensation,
            "pay_outliers": pay.outlier_notes(salaries, compensation["median"], currency),
            "skills": [{"skill": skill, "postings": count} for skill, count in ranked_skills[:15]],
            "postings_read_for_skills": len(extracted),
            "postings_with_top_skills": sum(bool(top_skills & set(found)) for found in skills_found.values()),
            "pay_quotes_rejected": dict(rejected),
        },
        "assumptions": assumptions,
    }

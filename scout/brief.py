"""Nodes that write the brief. Python owns the numbers; the LLM only words them."""

import re
from collections import Counter
from datetime import date
from typing import NamedTuple

from langchain_core.messages import ToolMessage

from scout import config, prompts, stats
from scout.llm import LLMUnavailable, ScoutLLM
from scout.relevance import seniority_level
from scout.schemas import (
    BriefWording,
    HiringOutlook,
    Insight,
    MarketBrief,
    QuestionAnswer,
    Recommendations,
    RunNotes,
    SearchMade,
    SourcePosting,
)
from scout.state import ScoutState


SKILL_COUNTING = (
    "The LLM named the skills and their other names; Python counted the postings by text matching. "
    "A posting counts if its text has the skill or another name for it, or if the LLM listed the skill for it"
)


class Fact(NamedTuple):
    """One finding in plain words, built in Python from the computed numbers."""

    key: str
    topic: str
    sentence: str
    evidence_count: int  # postings behind it


def build_facts(analysis: dict, location: str) -> list[Fact]:
    """The findings the brief may talk about. No evidence means no fact."""
    demand, pay = analysis["demand"], analysis["compensation"]
    total = demand["postings"]
    if not total:
        return []

    area = analysis["area_searched"]
    sentence = f"The search found {total} relevant postings from {demand['employers']} employers in {area}."
    facts = [Fact("volume", "demand", sentence, total)]
    if area != location:  # the search was widened, so say how much is really local
        sentence = f"{analysis['postings_in_location']} of these {total} postings name {location} as their location."
        facts.append(Fact("local", "demand", sentence, total))
    if analysis["postings_anywhere"]:  # the search also returns remote jobs, so do not count them as local
        sentence = f"{analysis['postings_anywhere']} of these {total} postings give their location as Anywhere (usually remote)."
        facts.append(Fact("anywhere", "demand", sentence, total))
    if demand["postings_with_date"]:
        dated = demand["postings_with_date"]
        sentence = (
            f"{demand['recent_postings']} of {dated} dated postings ({demand['recent_share_percent']}%) "
            f"were posted in the last {config.RECENT_DAYS} days."
        )
        facts.append(Fact("recency", "demand", sentence, dated))
    busiest = [employer for employer in demand["top_employers"] if employer["postings"] > 1]
    if busiest:
        names = ", ".join(f"{employer['name']} ({employer['postings']})" for employer in busiest)
        facts.append(
            Fact("employers", "demand", f"Employers with more than one posting: {names}.", sum(e["postings"] for e in busiest))
        )

    with_pay = pay["postings_with_pay"]
    facts.append(
        Fact("disclosure", "compensation", f"{with_pay} of {total} postings ({pay['disclosure_percent']}%) state their pay.", total)
    )
    if with_pay == 1:
        facts.append(Fact("pay", "compensation", f"The only stated pay is {money(pay['median'], pay)} a year.", 1))
    elif with_pay:
        sentence = f"The median stated pay is {money(pay['median'], pay)} a year"
        if pay["p25"] is not None:
            sentence += f", and the middle 50% is {money(pay['p25'], pay)} to {money(pay['p75'], pay)}"
        facts.append(Fact("pay", "compensation", f"{sentence}, based on {with_pay} postings.", with_pay))

    top_skills = analysis["skills"][: config.TOP_SKILLS]
    if top_skills:
        names = ", ".join(f"{item['skill']} ({item['postings']})" for item in top_skills)
        sentence = f"Most requested skills in {total} postings: {names}."
        facts.append(Fact("skills", "skills", sentence, analysis["postings_with_top_skills"]))
    return facts


def money(amount: int, pay: dict) -> str:
    return f"{pay['currency']} {amount:,}"


def numbers_in(text: str) -> set[str]:
    """'27 of 30 (90%)' -> {'27', '30', '90%'}. The % stays, so 27 and 27% are different."""
    return {number.replace(",", "") for number in re.findall(r"\d+(?:[.,]\d+)*%?", text)}


def uses_only(text: str, allowed: str) -> bool:
    """True if every number in the LLM's text is also in the facts."""
    return bool(text.strip()) and numbers_in(text) <= numbers_in(allowed)


def write_brief(state: ScoutState, llm: ScoutLLM) -> dict:
    """The LLM words the facts; Python checks the wording and assembles the MarketBrief."""
    analysis = state["analysis"]
    facts = build_facts(analysis, state["location"])
    area = analysis["area_searched"]
    all_facts = " ".join(fact.sentence for fact in facts)
    problems = []

    wording = None
    if facts:
        widened = area != state["location"]
        area_rule = prompts.WIDENED_AREA_RULE.format(area=area, location=state["location"]) if widened else ""
        prompt = prompts.WRITE_BRIEF.format(
            role=state["role"],
            location=state["location"],
            area_rule=area_rule,
            facts="\n".join(f"- {fact.key}: {fact.sentence}" for fact in facts),
            titles=", ".join(state["search_plan"]["title_variants"]),
        )
        try:
            wording = llm.write(BriefWording, prompt)
        except LLMUnavailable as error:
            problems.append(f"The brief uses plain wording because no LLM was available: {error}")

    written = {item.key: item.text for item in wording.insights} if wording else {}
    insights = []
    for fact in facts:
        text = written.get(fact.key, "")
        if not uses_only(text, fact.sentence):
            if text:
                problems.append(f"The model's '{fact.key}' sentence had a number that is not in the facts; replaced")
            text = fact.sentence
        insights.append(
            Insight(topic=fact.topic, text=text, confidence=stats.confidence(fact.evidence_count), evidence_count=fact.evidence_count)
        )

    summary = wording.summary if wording else ""
    if not uses_only(summary, all_facts):
        if summary:
            problems.append("The model's summary had a number that is not in the facts; replaced")
        summary = " ".join(fact.sentence for fact in facts[:3])
    if not facts:
        summary = (
            f"No relevant postings were found for {state['role']} in {state['location']}, "
            "so this brief cannot describe the market. See the run notes for what was tried."
        )

    # Only a planned title at the requested level; otherwise the role itself.
    job_title = wording.job_title if wording else ""
    planned = [title.lower() for title in state["search_plan"]["title_variants"]]
    if job_title.lower() not in planned or seniority_level(job_title) != seniority_level(state["seniority"]):
        job_title = state["role"]
        if state["seniority"].lower() not in job_title.lower():
            job_title = f"{state['seniority']} {job_title}"
    if job_title.islower():
        job_title = job_title.title()
    rating, outlook_confidence, reason = stats.hiring_outlook(analysis["demand"])
    errors = state.get("errors", []) + llm.problems + problems
    brief = MarketBrief(
        role=state["role"],
        location=state["location"],
        area_searched=area,
        date=date.today().isoformat(),
        summary=summary,
        insights=insights,
        recommendations=Recommendations(
            job_title=job_title,
            salary_band=salary_band(analysis["compensation"]),
            top_skills=[item["skill"] for item in analysis["skills"][: config.TOP_SKILLS]],
        ),
        hiring_outlook=HiringOutlook(rating=rating, confidence=outlook_confidence, reason=reason),
        metrics=analysis,
        run_notes=build_run_notes(state, errors),
        sources=build_sources(state),
    )
    return {"brief": brief.model_dump()}


def salary_band(pay: dict) -> str:
    if pay["p25"] is None:
        count = pay["postings_with_pay"]
        return f"Not enough data: only {count} of the {config.MIN_SALARIES_FOR_RANGE} stated salaries needed"
    return f"{money(pay['p25'], pay)} to {money(pay['p75'], pay)} a year"


def build_run_notes(state: ScoutState, problems: list[str]) -> RunNotes:
    pairs = zip(state.get("questions_asked", []), state.get("answers_given", []))
    return RunNotes(
        request=state["request_text"],
        questions_and_answers=[QuestionAnswer(question=q, answer=a) for q, a in pairs],
        plan_decision=state.get("plan_decision"),
        postings_analysed=len(state["postings"]),
        postings_excluded=dict(Counter(posting["reason"] for posting in state["excluded"])),
        pay_quotes_rejected=state["analysis"]["pay_quotes_rejected"],
        skill_counting=SKILL_COUNTING,
        pay_outliers=state["analysis"]["pay_outliers"],
        searches=list_searches(state),
        searches_added=state.get("searches_added", []),
        searches_broadened=state.get("broaden_log", []),
        assumptions=state.get("assumptions", []),
        problems=problems,
        jsearch_credits_used=state["credits_used"],
    )


def list_searches(state: ScoutState) -> list[SearchMade]:
    """Every search the agent made, read back from the tool results."""
    results = [m.artifact for m in state["messages"] if isinstance(m, ToolMessage) and m.artifact]
    return [
        SearchMade(**result["search"], postings_found=len(result["postings"]), error=result["error"])
        for result in results
    ]


def build_sources(state: ScoutState) -> list[SourcePosting]:
    salaries = {salary["posting_id"]: salary for salary in state["salaries"]}
    sources = []
    for posting in state["postings"]:
        salary = salaries.get(posting["id"])
        sources.append(
            SourcePosting(
                title=posting["title"],
                company=posting["company"],
                location=posting["location"],
                posted_at=posting["posted_at"],
                url=posting["url"],
                skills=state["skills_found"][posting["id"]],
                pay_quote=salary["quote"] if salary else None,
                pay_source=salary["source"] if salary else None,
                yearly_pay=salary["value"] if salary else None,
            )
        )
    return sources


def render(state: ScoutState) -> dict:
    """Turn the brief into readable Markdown."""
    brief = MarketBrief.model_validate(state["brief"])
    advice, outlook, notes = brief.recommendations, brief.hiring_outlook, brief.run_notes
    lines = [
        f"# Talent market brief: {brief.role.title()}, {brief.location}",
        f"*{brief.date}, based on {notes.postings_analysed} relevant job postings in {brief.area_searched}*",
        "",
        "## Summary",
        brief.summary,
        "",
        "## Insights",
        *([f"- **[{i.confidence}]** {i.text} *(evidence: {i.evidence_count})*" for i in brief.insights] or ["- None"]),
        "",
        "## Recommendations",
        f"- **Job title:** {advice.job_title}",
        f"- **Salary band:** {advice.salary_band}",
        f"- **Skills to lead with:** {', '.join(advice.top_skills) or 'Not enough data'}",
        "",
        f"## Hiring outlook: {outlook.rating}",
        f"**[{outlook.confidence}]** {outlook.reason}",
        "",
        "## Run notes",
        f"- **Request:** {notes.request}",
    ]
    if notes.questions_and_answers:
        lines += [f"- **Asked:** {qa.question} **Answer:** {qa.answer}" for qa in notes.questions_and_answers]
    else:
        lines.append("- **Questions asked:** none, the request was clear")
    if notes.plan_decision:
        lines.append(f"- **Search plan:** {notes.plan_decision}")
    lines.append(f"- **Postings analysed:** {notes.postings_analysed} (links are in the JSON file)")
    for search in notes.searches:
        pages = "1 page" if search.pages == 1 else f"{search.pages} pages"
        found = search.error or f"{search.postings_found} postings"
        lines.append(f"- **Search:** {search.query} ({search.country}, {pages}): {found}")
    lines += [f"- **Search added by the guardrail:** {search}; the model had skipped it" for search in notes.searches_added]
    lines += [f"- **Excluded:** {count} ({reason})" for reason, count in notes.postings_excluded.items()]
    lines.append(f"- **Skill counts:** {notes.skill_counting}")
    lines += [f"- **Pay text rejected:** {count} ({reason})" for reason, count in notes.pay_quotes_rejected.items()]
    lines += [f"- **Possible pay outlier:** {note}" for note in notes.pay_outliers]
    lines += [f"- **Search broadened:** {note}" for note in notes.searches_broadened]
    lines += [f"- **Assumption:** {note}" for note in notes.assumptions]
    lines += [f"- **Problem handled:** {note}" for note in notes.problems]
    lines += [
        "",
        f"*Confidence: High = {config.HIGH_CONFIDENCE} or more postings behind the insight, "
        f"Medium = {config.MEDIUM_CONFIDENCE} to {config.HIGH_CONFIDENCE - 1}, Low = fewer.*",
    ]
    return {"brief_markdown": "\n".join(lines)}

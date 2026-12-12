"""Nodes that understand the request and gather postings.

Each node does one job and returns only the state fields it changed.
"""

from typing import get_args
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from scout import config, memory, prompts, relevance, stats
from scout.jsearch import JSearchClient
from scout.llm import LLMUnavailable, ScoutLLM
from scout.pay import CURRENCY_BY_COUNTRY
from scout.schemas import ClarityCheck, DatePosted, PlannedSearch
from scout.state import ScoutState, SearchPlan
from scout.tools import search_query

# ---------- 1. Understand the request ----------


def intake(state: ScoutState) -> dict:
    """Clean the request and set the counters to zero."""
    return {
        "request_text": state["request_text"].strip(),
        "wants_plan_review": state.get("wants_plan_review", False),
        "clarify_rounds": 0,
        "broaden_retries": 0,
        "credits_used": 0,
        "postings": [],
    }


def check_clarity(state: ScoutState, llm: ScoutLLM) -> dict:
    """The LLM extracts the details and judges whether we can search."""
    asked, answered = state.get("questions_asked", []), state.get("answers_given", [])
    conversation = "\n".join(f"Q: {q}\nA: {a}" for q, a in zip(asked, answered)) or "(none)"
    check = llm.ask(
        ClarityCheck,
        prompts.CHECK_CLARITY.format(request_text=state["request_text"], conversation=conversation),
    )

    # Do not rely on the LLM alone: without a role and a location we cannot search.
    is_clear = check.is_clear and bool(check.role.strip()) and bool(check.location.strip())
    questions = check.questions[:3] or ["Which job role and which city or region do you mean?"]

    update = {
        "role": check.role.strip(),
        "location": check.location.strip(),
        "country": check.country.strip().lower() or "us",
        "seniority": check.seniority,
        "work_mode": check.work_mode,
        "currency": check.currency.upper(),
        "is_clear": is_clear,
        "questions": [] if is_clear else questions,
    }
    if not is_clear and state["clarify_rounds"] >= config.MAX_CLARIFY_ROUNDS:
        guess = check.best_guess or f"role '{check.role}' in '{check.location or check.country}'"
        update["assumptions"] = [f"The request was still unclear, so we assumed: {guess}"]
    return update


def clarify(state: ScoutState) -> dict:
    """Pause the graph, show the questions, and store the answers when resumed.

    LangGraph runs this node again from its first line on resume, so nothing
    costly (such as an LLM call) may come before interrupt().
    """
    answers = interrupt({"questions": state["questions"]})
    return {
        "questions_asked": state["questions"],
        "answers_given": answers,
        "questions": [],
        "clarify_rounds": state["clarify_rounds"] + 1,
    }


def choose_currency(state: ScoutState, store: BaseStore) -> dict:
    """The currency the user wrote, else the remembered one, else the country's own."""
    wanted = state["currency"]
    user_text = " ".join([state["request_text"], *state.get("answers_given", [])])
    if memory.is_written_in(wanted, user_text):
        memory.remember_currency(store, wanted)
        return {"assumptions": [f"Salaries are shown in {wanted}, as requested. This is remembered for later runs"]}

    remembered = memory.remembered_currency(store)
    currency = remembered or CURRENCY_BY_COUNTRY.get(state["country"], "USD")
    source = "remembered from an earlier request" if remembered else "based on the country"
    unsupported = f" ({wanted} is not supported)" if wanted and wanted not in config.UNITS_PER_USD else ""
    return {"currency": currency, "assumptions": [f"Salaries are shown in {currency}, {source}{unsupported}"]}


# ---------- 2. Gather postings ----------


def plan_search(state: ScoutState, llm: ScoutLLM) -> dict:
    """The LLM picks title variants; Python adds the fixed settings."""
    planned = llm.plan(
        PlannedSearch,
        prompts.PLAN_SEARCH.format(
            role=state["role"],
            location=state["location"] or state["country"],
            seniority=state["seniority"] or "any",
            work_mode=state["work_mode"] or "any",
        ),
    )
    return {
        "search_plan": {
            "title_variants": relevance.keep_same_job_titles(planned.title_variants, state["role"]),
            "location": planned.location,
            "country": state["country"],
            "date_posted": planned.date_posted,
            "remote_only": state["work_mode"] == "remote",
            "target_postings": config.MIN_POSTINGS,
        }
    }


def review_plan(state: ScoutState) -> dict:
    """Second pause: show the plan, and continue with the version the user approves."""
    plan = state["search_plan"]
    approved = apply_edits(plan, interrupt({"plan": plan}))
    if approved == plan:
        return {"plan_decision": "Approved without changes"}

    update = {"search_plan": approved, "plan_decision": describe_edits(plan, approved)}
    if approved["location"] != plan["location"]:
        update["location"] = approved["location"]  # the brief is now about this place
    if approved["title_variants"][0] != plan["title_variants"][0]:
        update["role"] = approved["title_variants"][0]  # the first title names the role
    return update


def apply_edits(plan: SearchPlan, edited: dict) -> SearchPlan:
    """The plan with the user's titles, location and dates. Empty or unknown values change nothing."""
    titles = {}
    for title in edited.get("title_variants", []):
        if title.strip():
            titles.setdefault(title.strip().lower(), title.strip())  # drop repeated titles
    date_posted = edited.get("date_posted")
    return {
        **plan,
        "title_variants": list(titles.values()) or plan["title_variants"],
        "location": edited.get("location", "").strip() or plan["location"],
        "date_posted": date_posted if date_posted in get_args(DatePosted) else plan["date_posted"],
    }


def describe_edits(old: SearchPlan, new: SearchPlan) -> str:
    changes = []
    if new["title_variants"] != old["title_variants"]:
        changes.append(f"titles: {', '.join(new['title_variants'])}")
    if new["location"] != old["location"]:
        changes.append(f"location: {new['location']}")
    if new["date_posted"] != old["date_posted"]:
        changes.append(f"dates: {new['date_posted']}")
    return f"Edited by the user ({'; '.join(changes)})"


def next_titles(plan: SearchPlan, done: list[dict]) -> list[str]:
    """The planned titles not yet searched in this location, in plan order."""
    searched = {(call["title"], call["location"]) for call in done}
    return [title for title in plan["title_variants"] if (title, plan["location"]) not in searched]


def fetch(state: ScoutState, llm: ScoutLLM, search_jobs: BaseTool) -> dict:
    """The model issues the search calls. ToolNode runs them in the next node."""
    plan = state["search_plan"]
    done = [call["args"] for m in state.get("messages", []) if isinstance(m, AIMessage) for call in m.tool_calls]
    new_titles = next_titles(plan, done)
    titles = (new_titles or plan["title_variants"])[: config.MAX_SEARCHES_PER_FETCH]
    max_pages = config.MAX_PAGES_PER_SEARCH if done else 1  # start cheap, go deeper only if needed
    min_pages = 1 if new_titles else max_pages  # repeating a title only helps with more pages

    prompt = prompts.FETCH.format(
        titles="\n".join(f"{number}. {title}" for number, title in enumerate(titles, start=1)),
        location=plan["location"],
        country=plan["country"],
        date_posted=plan["date_posted"],
        remote_only=plan["remote_only"],
        target=plan["target_postings"],
        found=len(state["postings"]),
        max_pages=max_pages,
    )
    try:
        reply = llm.choose_tools([search_jobs], prompt)
    except LLMUnavailable as error:
        if not state["postings"]:
            raise  # nothing to report on yet
        return {"messages": [AIMessage(content="")], "errors": [f"Could not search further: {error}"]}

    # The model issues the calls and chooses the pages. Python makes sure that every planned title
    # is searched exactly once, in plan order, with the settings of the plan.
    requested = {str(call["args"].get("title", "")).strip().lower(): call for call in reply.tool_calls}
    tool_calls, added = [], []
    for title in titles:
        call = requested.get(title.lower())
        pages = int(call["args"].get("num_pages") or 1) if call else 1
        pages = min(max(pages, min_pages), max_pages)
        if not call:  # guardrail: the model skipped this title
            added.append(f"{search_query(title, plan['location'])} ({pages} page{'s' if pages > 1 else ''})")
        args = {
            "title": title,
            "location": plan["location"],
            "country": plan["country"],
            "num_pages": pages,
            "date_posted": plan["date_posted"],
            "remote_only": plan["remote_only"],
        }
        call_id = call["id"] if call else f"guardrail-{uuid4()}"
        tool_calls.append({"name": search_jobs.name, "id": call_id, "args": args})
    return {"messages": [AIMessage(content="", tool_calls=tool_calls)], "searches_added": added}


def dedupe_and_count(state: ScoutState, client: JSearchClient) -> dict:
    """Collect all results so far, drop duplicates and postings for other jobs, and count."""
    results = [m for m in state["messages"] if isinstance(m, ToolMessage)]
    found = [posting for m in results if m.artifact for posting in m.artifact["postings"]]
    unique = stats.remove_duplicates(found)
    relevant, excluded = relevance.split_relevant(
        unique, state["search_plan"]["title_variants"], state["seniority"]
    )

    return {
        "postings": relevant,
        "excluded": excluded,
        "data_is_thin": len(relevant) < config.MIN_POSTINGS,
        "credits_used": client.credits_used,
        "errors": latest_search_errors(state["messages"]),
    }


def latest_search_errors(messages: list) -> list[str]:
    """Errors from the newest round only (older ones are already in state)."""
    errors = []
    for message in reversed(messages):
        if not isinstance(message, ToolMessage):
            break
        if message.status == "error":  # e.g. the model sent invalid arguments
            errors.append(f"Search tool error: {message.content}")
        elif message.artifact["error"]:
            errors.append(message.artifact["error"])
    return errors[::-1]


def broaden(state: ScoutState, llm: ScoutLLM) -> dict:
    """Too few postings: the LLM suggests a wider plan, and we go back to fetch."""
    plan = state["search_plan"]
    prompt = prompts.BROADEN.format(
        found=len(state["postings"]),
        target=plan["target_postings"],
        role=state["role"],
        titles=", ".join(plan["title_variants"]),
        location=plan["location"],
        date_posted=plan["date_posted"],
    )
    try:
        wider = llm.plan(PlannedSearch, prompt)
    except LLMUnavailable as error:
        if not state["postings"]:
            raise  # nothing to report on yet
        return {
            "broaden_retries": config.MAX_BROADEN_RETRIES,
            "errors": [f"Could not broaden the search: {error}"],
        }
    old_titles = plan["title_variants"]
    known = [title.lower() for title in old_titles]  # keep all of these: the user may have chosen them
    suggested = relevance.keep_same_job_titles(wider.title_variants, old_titles[0])
    new_titles = [title for title in suggested if title.lower() not in known]
    retry = state["broaden_retries"] + 1
    # Widen the area only once (city -> state), so the brief stays about the place asked for.
    location = wider.location if retry == 1 else plan["location"]
    update = {
        "search_plan": {
            **plan,
            "title_variants": old_titles + new_titles,
            "location": location,
            "date_posted": "all",
        },
        "broaden_retries": retry,
        "broaden_log": [
            f"Retry {retry}: had {len(state['postings'])} postings; "
            f"added titles: {', '.join(new_titles) or 'none'}; searched in {location}"
        ],
    }
    if location != plan["location"]:
        update["assumptions"] = [
            f"Search widened from '{plan['location']}' to '{location}', "
            f"so some postings may be outside {state['location']}"
        ]
    return update

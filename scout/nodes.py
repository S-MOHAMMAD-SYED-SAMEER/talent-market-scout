"""The graph's nodes. Each does one job and returns only the state fields it changed."""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import interrupt

from scout import config, prompts, stats
from scout.jsearch import JSearchClient
from scout.llm import ask_structured
from scout.schemas import ClarityCheck, PlannedSearch
from scout.state import ScoutState

CURRENCY_BY_COUNTRY = {
    "in": "INR", "us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD", "sg": "SGD", "ae": "AED",
    "de": "EUR", "fr": "EUR", "es": "EUR", "it": "EUR", "nl": "EUR", "ie": "EUR",
}  # fmt: skip


# ---------- 1. Understand the request ----------


def intake(state: ScoutState) -> dict:
    """Clean the request and set the counters to zero."""
    return {
        "request_text": state["request_text"].strip(),
        "clarify_rounds": 0,
        "broaden_retries": 0,
        "credits_used": 0,
        "postings": [],
    }


def check_clarity(state: ScoutState, llm: BaseChatModel) -> dict:
    """The LLM extracts the details and judges whether we can search."""
    asked, answered = state.get("questions_asked", []), state.get("answers_given", [])
    conversation = "\n".join(f"Q: {q}\nA: {a}" for q, a in zip(asked, answered)) or "(none)"
    check = ask_structured(
        llm,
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


# ---------- 2. Gather postings ----------


def plan_search(state: ScoutState, llm: BaseChatModel) -> dict:
    """The LLM picks title variants; Python adds the fixed settings."""
    planned = ask_structured(
        llm,
        PlannedSearch,
        prompts.PLAN_SEARCH.format(
            role=state["role"],
            location=state["location"] or state["country"],
            seniority=state["seniority"] or "any",
            work_mode=state["work_mode"] or "any",
        ),
    )
    update = {
        "search_plan": {
            "title_variants": planned.title_variants or [state["role"]],
            "location": planned.location,
            "country": state["country"],
            "date_posted": planned.date_posted,
            "remote_only": state["work_mode"] == "remote",
            "target_postings": config.MIN_POSTINGS,
        }
    }
    if not state["currency"]:
        currency = CURRENCY_BY_COUNTRY.get(state["country"], "USD")
        update["currency"] = currency
        update["assumptions"] = [
            f"Salaries are in {currency}, based on the country (JSearch gives no currency)"
        ]
    return update


def fetch(state: ScoutState, llm: BaseChatModel, search_jobs: BaseTool) -> dict:
    """The model decides which searches to run. ToolNode runs them in the next node."""
    plan = state["search_plan"]
    done = [call["args"] for m in state.get("messages", []) if isinstance(m, AIMessage) for call in m.tool_calls]
    prompt = prompts.FETCH.format(
        titles=", ".join(plan["title_variants"]),
        location=plan["location"],
        country=plan["country"],
        date_posted=plan["date_posted"],
        remote_only=plan["remote_only"],
        target=plan["target_postings"],
        found=len(state["postings"]),
        done="\n".join(f"- {args}" for args in done) or "(none)",
        max_searches=config.MAX_SEARCHES_PER_FETCH,
        max_pages=config.MAX_PAGES_PER_SEARCH,
    )
    reply = llm.bind_tools([search_jobs]).invoke(prompt)

    # The model chooses the titles, how many searches and how many pages.
    # Python enforces the limits, and keeps every search inside the plan.
    tool_calls = reply.tool_calls[: config.MAX_SEARCHES_PER_FETCH]
    for call in tool_calls:
        pages = call["args"].get("num_pages") or 1
        call["args"]["num_pages"] = min(max(int(pages), 1), config.MAX_PAGES_PER_SEARCH)
        for setting in ("location", "country", "date_posted", "remote_only"):
            call["args"][setting] = plan[setting]

    update = {"messages": [AIMessage(content="", tool_calls=tool_calls)]}
    if not tool_calls:
        update["errors"] = ["The model did not request any search in this round"]
    return update


def dedupe_and_count(state: ScoutState, client: JSearchClient) -> dict:
    """Collect all results so far, drop duplicates and off-topic titles, and count."""
    results = [m for m in state["messages"] if isinstance(m, ToolMessage)]
    found = [posting for m in results if m.artifact for posting in m.artifact["postings"]]
    unique = stats.remove_duplicates(found)
    titles = state["search_plan"]["title_variants"]
    relevant = [posting for posting in unique if stats.is_relevant(posting, titles)]

    return {
        "postings": relevant,
        "offtopic_count": len(unique) - len(relevant),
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


def broaden(state: ScoutState, llm: BaseChatModel) -> dict:
    """Too few postings: the LLM suggests a wider plan, and we go back to fetch."""
    plan = state["search_plan"]
    wider = ask_structured(
        llm,
        PlannedSearch,
        prompts.BROADEN.format(
            found=len(state["postings"]),
            target=plan["target_postings"],
            role=state["role"],
            titles=", ".join(plan["title_variants"]),
            location=plan["location"],
            date_posted=plan["date_posted"],
        ),
    )
    new_titles = [t for t in wider.title_variants if t not in plan["title_variants"]]
    retry = state["broaden_retries"] + 1
    # Widen the area only once (city -> state), so the brief stays about the place asked for.
    location = wider.location if retry == 1 else plan["location"]
    update = {
        "search_plan": {
            **plan,
            "title_variants": plan["title_variants"] + new_titles,
            "location": location,
            "date_posted": "all",
        },
        "broaden_retries": retry,
        "broaden_log": [
            f"Retry {retry}: had {len(state['postings'])} postings; "
            f"added titles {new_titles}; location '{location}'"
        ],
    }
    if location != plan["location"]:
        update["assumptions"] = [
            f"Search widened from '{plan['location']}' to '{location}', "
            f"so some postings may be outside {state['location']}"
        ]
    return update


# ---------- 3. Analyse and write (simple versions until Phase 2) ----------


def analyse(state: ScoutState) -> dict:
    """Phase 1 stub: a few numbers computed in Python."""
    postings = state["postings"]
    update = {
        "analysis": {
            "postings_analysed": len(postings),
            "postings_with_pay": sum(p["min_salary"] is not None for p in postings),
            "top_employers": stats.top_employers(postings),
        }
    }
    if state["data_is_thin"]:
        update["assumptions"] = [
            f"Thin data: only {len(postings)} relevant postings after broadening the search "
            f"{state['broaden_retries']} time(s) (target {config.MIN_POSTINGS}); directional only"
        ]
    return update


def write_brief(state: ScoutState) -> dict:
    """Phase 1 stub: a short brief without the LLM."""
    analysis = state["analysis"]
    brief = {
        "role": state["role"],
        "location": state["location"],
        **analysis,
        "questions_asked": state.get("questions_asked", []),
        "answers_given": state.get("answers_given", []),
        "assumptions": state.get("assumptions", []),
    }
    lines = [
        f"# {state['role'].title()} in {state['location']}",
        f"- Relevant postings: {analysis['postings_analysed']}",
        f"- Postings that state pay: {analysis['postings_with_pay']}",
        "- Top employers: " + ", ".join(f"{name} ({n})" for name, n in analysis["top_employers"]),
    ]
    return {"brief": brief, "brief_markdown": "\n".join(lines)}

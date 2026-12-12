"""Connects the nodes into a LangGraph StateGraph."""

from functools import partial
from typing import Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Send

from scout import analysis, brief, config, nodes
from scout.jsearch import JSearchClient
from scout.llm import ScoutLLM
from scout.state import ScoutState
from scout.tools import make_search_jobs_tool


def route_after_clarity(state: ScoutState) -> Literal["clarify", "choose_currency"]:
    """Decision 1: is the request clear, or have we already asked twice?"""
    if state["is_clear"] or state["clarify_rounds"] >= config.MAX_CLARIFY_ROUNDS:
        return "choose_currency"
    return "clarify"


def route_after_plan(state: ScoutState) -> Literal["review_plan", "fetch"]:
    """Optional stop: does the user want to check the plan before we spend credits?"""
    return "review_plan" if state["wants_plan_review"] else "fetch"


def route_after_count(state: ScoutState) -> Literal["split_batches", "broaden"]:
    """Decision 2: enough postings, or nothing more we are allowed to try?"""
    enough = len(state["postings"]) >= config.MIN_POSTINGS
    retries_used_up = state["broaden_retries"] >= config.MAX_BROADEN_RETRIES
    credits_used_up = state["credits_used"] >= config.MAX_CREDITS_PER_RUN
    if enough or retries_used_up or credits_used_up:
        return "split_batches"
    return "broaden"


def send_batches(state: ScoutState) -> list[Send] | Literal["merge"]:
    """Start one copy of `read_batch` per batch. They run side by side; `merge` waits for all."""
    return [Send("read_batch", batch) for batch in state["batches"]] or "merge"


def build_graph(llm: ScoutLLM, client: JSearchClient, store: BaseStore | None = None) -> CompiledStateGraph:
    """Build one graph per run. `partial` hands each node the objects it needs.

    LangGraph itself hands the store to every node that has a `store` parameter.
    """
    search_jobs = make_search_jobs_tool(client)
    graph = StateGraph(ScoutState)

    graph.add_node("intake", nodes.intake)
    graph.add_node("check_clarity", partial(nodes.check_clarity, llm=llm))
    graph.add_node("clarify", nodes.clarify)
    graph.add_node("choose_currency", nodes.choose_currency)
    graph.add_node("plan_search", partial(nodes.plan_search, llm=llm))
    graph.add_node("review_plan", nodes.review_plan)
    graph.add_node("fetch", partial(nodes.fetch, llm=llm, search_jobs=search_jobs))
    graph.add_node("search_tool", ToolNode([search_jobs], handle_tool_errors=True))
    graph.add_node("dedupe_and_count", partial(nodes.dedupe_and_count, client=client))
    graph.add_node("broaden", partial(nodes.broaden, llm=llm))
    graph.add_node("split_batches", analysis.split_batches)
    graph.add_node("read_batch", partial(analysis.read_batch, llm=llm))
    graph.add_node("merge", analysis.merge)
    graph.add_node("write_brief", partial(brief.write_brief, llm=llm))
    graph.add_node("render", brief.render)

    graph.add_edge(START, "intake")
    graph.add_edge("intake", "check_clarity")
    graph.add_conditional_edges("check_clarity", route_after_clarity)
    graph.add_edge("clarify", "check_clarity")
    graph.add_edge("choose_currency", "plan_search")
    graph.add_conditional_edges("plan_search", route_after_plan)
    graph.add_edge("review_plan", "fetch")
    graph.add_edge("fetch", "search_tool")
    graph.add_edge("search_tool", "dedupe_and_count")
    graph.add_conditional_edges("dedupe_and_count", route_after_count)
    graph.add_edge("broaden", "fetch")
    graph.add_conditional_edges("split_batches", send_batches, ["read_batch", "merge"])
    graph.add_edge("read_batch", "merge")
    graph.add_edge("merge", "write_brief")
    graph.add_edge("write_brief", "render")
    graph.add_edge("render", END)

    # The checkpointer saves this run after every step, so it can pause and resume.
    # The store keeps preferences for all later runs.
    return graph.compile(checkpointer=MemorySaver(), store=store or InMemoryStore())

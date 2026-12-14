from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from backend.runs.followup import await_followup, handle_followup
from backend.runs.intake import assess_scope, clarify, plan_search, review_plan
from backend.runs.report import aggregate_metrics, analyze_batch, build_brief
from backend.runs.search import broaden_search, evaluate_relevance, route_search, search_adzuna
from backend.runs.state import RunState


def _route_after_scope(state: RunState) -> str:
    if state.get("llm_error"):
        if state.get("questions"):
            return "clarify"
        if state.get("artifacts"):
            return "await_followup"
    return "clarify" if state.get("questions") else "plan_search"


def _route_after_plan(state: RunState) -> str:
    if state.get("llm_error"):
        return "clarify" if state.get("questions") else "await_followup"
    return "review_plan"


builder = StateGraph(RunState)
builder.add_node("assess_scope", assess_scope)
builder.add_node("clarify", clarify)
builder.add_node("plan_search", plan_search)
builder.add_node("review_plan", review_plan)
builder.add_node("search_adzuna", search_adzuna)
builder.add_node("evaluate_relevance", evaluate_relevance)
builder.add_node("broaden_search", broaden_search)
builder.add_node("analyze_batch", analyze_batch)
builder.add_node("aggregate_metrics", aggregate_metrics)
builder.add_node("build_brief", build_brief)
builder.add_node("await_followup", await_followup)
builder.add_node("handle_followup", handle_followup)
builder.add_edge(START, "assess_scope")
builder.add_conditional_edges(
    "assess_scope",
    _route_after_scope,
    ["clarify", "plan_search", "await_followup"],
)
builder.add_edge("clarify", "assess_scope")
builder.add_conditional_edges(
    "plan_search",
    _route_after_plan,
    ["review_plan", "clarify", "await_followup"],
)
builder.add_edge("review_plan", "search_adzuna")
builder.add_conditional_edges(
    "search_adzuna",
    lambda state: "review_plan" if state.get("llm_error") else "evaluate_relevance",
    ["review_plan", "evaluate_relevance"],
)
builder.add_conditional_edges(
    "broaden_search",
    lambda state: "review_plan" if state.get("llm_error") else "search_adzuna",
    ["review_plan", "search_adzuna"],
)
builder.add_conditional_edges(
    "evaluate_relevance", route_search, ["broaden_search", "analyze_batch", "aggregate_metrics", "review_plan"]
)
builder.add_edge("analyze_batch", "aggregate_metrics")
builder.add_conditional_edges(
    "aggregate_metrics",
    lambda state: "review_plan" if state.get("llm_error") else "build_brief",
    ["build_brief", "review_plan"],
)
builder.add_conditional_edges(
    "build_brief",
    lambda state: "review_plan" if state.get("llm_error") else "await_followup",
    ["await_followup", "review_plan"],
)
builder.add_edge("await_followup", "handle_followup")
builder.add_conditional_edges(
    "handle_followup",
    lambda state: "assess_scope" if state.get("followup_action") == "refine_search" else "await_followup",
    ["assess_scope", "await_followup"],
)
active_store: BaseStore = InMemoryStore()
workflow = builder.compile(checkpointer=InMemorySaver(), store=active_store)


def configure_persistence(checkpointer: BaseCheckpointSaver, store: BaseStore) -> None:
    global workflow, active_store
    active_store = store
    workflow = builder.compile(checkpointer=checkpointer, store=store)


def configure_checkpointer(checkpointer: BaseCheckpointSaver) -> None:
    configure_persistence(checkpointer, active_store)

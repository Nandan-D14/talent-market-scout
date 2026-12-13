from collections import Counter
from itertools import batched
from operator import add
from threading import Lock
from typing import Annotated, Literal, TypedDict
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt
from pydantic import BaseModel, PositiveInt, StringConstraints

from backend.adzuna import AdzunaError, Country, make_adzuna_tool
from backend.model import choose_search_title, summarize_brief

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ScopeField = Literal["role", "location"]
PostingSource = Literal["sample", "adzuna"]
ANALYSIS_BATCH_SIZE = 25
ANALYSIS_CONCURRENCY = 2
MAX_BROADENING_RETRIES = 2


class HiringRequest(BaseModel):
    role: Text
    location: Text
    country: Country | None = None


class ClarificationAnswers(BaseModel):
    role: Text | None = None
    location: Text | None = None


class Question(BaseModel):
    field: ScopeField
    prompt: str


class SearchPlan(BaseModel):
    title_query: Text
    location: Text
    country: Country | None = None
    lookback_days: PositiveInt = 30
    target_postings: PositiveInt = 200


class SearchAttempt(BaseModel):
    title_query: str
    lookback_days: int
    query_source: Literal["model", "planned"]
    new_relevant_postings: int
    error: str | None = None


class MarketBrief(BaseModel):
    role: str
    location: str
    source: PostingSource = "sample"
    posting_count: int
    posting_shortfall: int
    skills: dict[str, int]
    summary: str
    summary_source: Literal["template", "llm"] = "template"


class RunResponse(BaseModel):
    thread_id: str
    status: Literal["needs_clarification", "completed"]
    questions: list[Question] = []
    search_plan: SearchPlan | None = None
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief | None = None


class RunState(TypedDict, total=False):
    request: dict[str, str]
    questions: list[dict[str, str]]
    search_plan: dict[str, str | int | None]
    search_attempts: list[dict[str, str | int | None]]
    live_postings: dict[str, list[str]]
    postings: list[list[str]]
    source: PostingSource
    batch_skills: Annotated[list[dict[str, int]], add]
    brief: dict


# Each tuple represents the skills listed in one fictional job posting.
SAMPLE_POSTINGS = {
    ("data analyst", "bangalore"): [
        ("SQL", "Python", "Tableau"),
        ("SQL", "Excel"),
        ("SQL", "Python"),
    ],
    ("civil engineer", "dallas"): [
        ("AutoCAD", "Site Planning"),
        ("AutoCAD", "Project Management"),
    ],
}


def assess_scope(state: RunState) -> dict:
    request = state["request"]
    questions = []
    if request["role"].casefold() in {"engineer", "manager", "analyst", "developer"}:
        questions.append({"field": "role", "prompt": "What specialty or job title should we search for?"})
    if request["location"].casefold() in {"texas", "india", "us", "usa", "united states"}:
        questions.append({"field": "location", "prompt": "Which city or metro area should we search?"})
    return {"questions": questions}


def clarify(state: RunState) -> dict:
    answers = interrupt(state["questions"])
    return {"request": state["request"] | answers}


def plan_search(state: RunState) -> dict:
    request = state["request"]
    plan = SearchPlan.model_validate({
        "title_query": request["role"],
        "location": request["location"],
        "country": request.get("country"),
    })
    return {"search_plan": plan.model_dump()}


def load_sample_postings(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    sample_key = (plan.title_query.casefold(), plan.location.casefold())
    postings = SAMPLE_POSTINGS.get(sample_key, [])
    return {"postings": [list(skills) for skills in postings], "source": "sample"}


def search_adzuna(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    if plan.country is None:
        raise ValueError("An Adzuna search requires a country")
    attempts = state.get("search_attempts", [])
    previous_postings = state.get("live_postings", {})
    lookback = plan.lookback_days * (len(attempts) + 1)
    search_tool = make_adzuna_tool(
        plan.country, plan.location, lookback,
        plan.target_postings - len(previous_postings), set(previous_postings),
    )
    selected_title = choose_search_title(search_tool, {
        "requested_role": plan.title_query,
        "location": plan.location,
        "country": plan.country,
        "lookback_days": lookback,
        "previous_attempts": attempts,
    })
    title = selected_title or plan.title_query
    try:
        results = search_tool.invoke({"title": title})
    except AdzunaError as error:
        raise HTTPException(error.status_code, str(error)) from None

    postings = previous_postings | results.postings
    if results.error and not postings:
        raise HTTPException(results.error.status_code, str(results.error)) from None
    attempt = SearchAttempt(
        title_query=title,
        lookback_days=lookback,
        query_source="model" if selected_title else "planned",
        new_relevant_postings=len(results.postings),
        error=str(results.error) if results.error else None,
    )
    return {
        "search_attempts": [*attempts, attempt.model_dump()],
        "live_postings": postings,
        "postings": list(postings.values()),
        "source": "adzuna",
    }


def dispatch_batches(state: RunState) -> list[Send] | Literal["build_brief"]:
    if not state["postings"]:
        return "build_brief"
    return [
        Send("analyze_batch", {"postings": list(batch)})
        for batch in batched(state["postings"], ANALYSIS_BATCH_SIZE)
    ]


def after_adzuna_search(state: RunState) -> list[Send] | Literal["search_adzuna", "build_brief"]:
    plan = SearchPlan.model_validate(state["search_plan"])
    attempts = state["search_attempts"]
    if (
        len(state["postings"]) < plan.target_postings
        and len(attempts) <= MAX_BROADENING_RETRIES
        and not attempts[-1]["error"]
    ):
        return "search_adzuna"
    return dispatch_batches(state)


def analyze_batch(state: RunState) -> dict:
    counts = Counter(skill for posting in state["postings"] for skill in set(posting))
    return {"batch_skills": [dict(counts)]}


def build_brief(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    role = plan.title_query
    location = plan.location
    posting_count = len(state["postings"])
    totals: Counter[str] = Counter()
    for counts in state["batch_skills"]:
        totals.update(counts)
    ranked_skills = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    source = state["source"]
    if source == "adzuna":
        summary = f"Adzuna returned {posting_count} unique postings for {role} in {location}."
    elif posting_count:
        summary = f"Analyzed {posting_count} fictional postings for {role} in {location}."
    else:
        summary = f"No sample postings are available for {role} in {location}."
    brief = MarketBrief(
        role=role,
        location=location,
        source=source,
        posting_count=posting_count,
        posting_shortfall=max(0, plan.target_postings - posting_count),
        skills=dict(ranked_skills),
        summary=summary,
    )
    if posting_count:
        summary = summarize_brief({
            "role": role,
            "location": location,
            "source": brief.source,
            "posting_count": posting_count,
            "target_postings": plan.target_postings,
            "top_skills": dict(ranked_skills[:5]),
        })
        if summary:
            brief.summary = summary
            brief.summary_source = "llm"
    return {"brief": brief.model_dump()}


builder = StateGraph(RunState)
builder.add_node("assess_scope", assess_scope)
builder.add_node("clarify", clarify)
builder.add_node("plan_search", plan_search)
builder.add_node("load_sample_postings", load_sample_postings)
builder.add_node("search_adzuna", search_adzuna)
builder.add_node("analyze_batch", analyze_batch)
builder.add_node("build_brief", build_brief)
builder.add_edge(START, "assess_scope")
builder.add_conditional_edges(
    "assess_scope",
    lambda state: "clarify" if state["questions"] else "plan_search",
    ["clarify", "plan_search"],
)
builder.add_edge("clarify", "assess_scope")
builder.add_conditional_edges(
    "plan_search",
    lambda state: "search_adzuna" if state["search_plan"]["country"] else "load_sample_postings",
    ["search_adzuna", "load_sample_postings"],
)
builder.add_conditional_edges(
    "load_sample_postings", dispatch_batches, ["analyze_batch", "build_brief"]
)
builder.add_conditional_edges(
    "search_adzuna", after_adzuna_search, ["search_adzuna", "analyze_batch", "build_brief"]
)
builder.add_edge("analyze_batch", "build_brief")
builder.add_edge("build_brief", END)
workflow = builder.compile(checkpointer=InMemorySaver())
resume_lock = Lock()

router = APIRouter(prefix="/api/runs")


def run_response(thread_id: str, state: RunState) -> RunResponse:
    questions = state["questions"]
    plan = state.get("search_plan")
    return RunResponse(
        thread_id=thread_id,
        status="needs_clarification" if questions else "completed",
        questions=[Question.model_validate(question) for question in questions],
        search_plan=SearchPlan.model_validate(plan) if plan is not None else None,
        search_attempts=[SearchAttempt.model_validate(item) for item in state.get("search_attempts", [])],
        brief=MarketBrief.model_validate(state["brief"]) if "brief" in state else None,
    )


@router.post("")
def start_run(request: HiringRequest) -> RunResponse:
    thread_id = str(uuid4())
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    state = workflow.invoke({"request": request.model_dump(exclude_none=True)}, config)
    return run_response(thread_id, state)


@router.post("/{thread_id}/resume")
def resume_run(thread_id: str, answers: ClarificationAnswers) -> RunResponse:
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    with resume_lock:
        snapshot = workflow.get_state(config)
        if not snapshot.values:
            raise HTTPException(404, "Run not found")
        if not snapshot.interrupts:
            raise HTTPException(409, "Run is not waiting for clarification")

        pending_fields = {question["field"] for question in snapshot.values["questions"]}
        updates = answers.model_dump(exclude_none=True)
        if not updates or not updates.keys() <= pending_fields:
            raise HTTPException(422, "Provide answers for the pending clarification fields")

        state = workflow.invoke(Command(resume=updates), config)
    return run_response(thread_id, state)

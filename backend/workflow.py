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
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.adzuna import AdzunaError, Country, make_adzuna_tool
from backend.intake import Intent, Message, Question, Text, assess_intent, fallback_intent, interpret
from backend.model import choose_search_title, summarize_brief

PostingSource = Literal["sample", "adzuna"]
ANALYSIS_BATCH_SIZE = 25
ANALYSIS_CONCURRENCY = 2
LOOKBACK_WINDOWS = (30, 60, 90)


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatRequest(InputModel):
    message: Message
    source: PostingSource = "adzuna"


class ChatAnswer(InputModel):
    message: Message


class HiringRequest(InputModel):
    role: Text
    location: Text
    country: Country | None = None


class ClarificationAnswers(InputModel):
    role: Text | None = None
    location: Text | None = None
    country: Text | None = None


class Approval(InputModel):
    titles: list[Text] = Field(min_length=1, max_length=3)
    location: Text
    country: Country
    max_days: Literal[30, 60, 90]

    @field_validator("titles")
    @classmethod
    def unique_titles(cls, titles: list[str]) -> list[str]:
        if len({title.casefold() for title in titles}) != len(titles):
            raise ValueError("Each job title must be different")
        if any(not any(char.isalnum() for char in title) for title in titles):
            raise ValueError("Enter a job title with letters or numbers")
        return titles


class SearchPlan(BaseModel):
    title_query: Text
    titles: list[Text]
    location: Text
    country: Country | None = None
    lookback_days: Literal[30] = 30
    max_days: Literal[30, 60, 90] = 90
    target_postings: Literal[200] = 200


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
    status: Literal["needs_clarification", "needs_approval", "completed"]
    notices: list[str] = []
    questions: list[Question] = []
    search_plan: SearchPlan | None = None
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief | None = None


class RunState(TypedDict, total=False):
    request: dict
    message: str
    chat: bool
    notices: list[str]
    questions: list[dict[str, str]]
    search_plan: dict
    search_error: tuple[int, str] | None
    search_attempts: list[dict[str, str | int | None]]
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
    previous = state["request"]
    live = state["source"] == "adzuna"
    pending = state.get("questions", [])
    notices = list(state.get("notices", []))
    if state["chat"]:
        message = state["message"]
        intent = interpret({"previous": previous, "pending": pending, "message": message}) if live else None
        if intent is None:
            intent = fallback_intent(previous, message, pending)
            if live and not notices:
                notices.append("OpenRouter could not interpret the request. I used the details available in chat.")
    else:
        intent = Intent.model_validate(previous)

    # An explicit reply can disambiguate names such as London, Canada.
    country_reply = ""
    if pending and pending[0]["field"] == "country":
        country_reply = state["message"] if state["chat"] else previous.get("country", "")
    questions = assess_intent(intent, live, country_reply=country_reply)
    return {
        "request": intent.model_dump(exclude={"questions"}, exclude_none=True),
        "questions": questions,
        "notices": notices,
    }


def clarify(state: RunState) -> dict:
    answers = interrupt(state["questions"])
    if state["chat"]:
        return {"message": answers["message"]}
    return {"request": state["request"] | answers}


def plan_search(state: RunState) -> dict:
    intent = Intent.model_validate(state["request"])
    titles = []
    for title in [intent.role, *intent.variants]:
        if title and title.casefold() not in {item.casefold() for item in titles}:
            titles.append(title)
    plan = SearchPlan(
        title_query=titles[0],
        titles=titles,
        location=intent.location,
        country=intent.country if state["source"] == "adzuna" else None,
    )
    return {"search_plan": plan.model_dump()}


def review_plan(state: RunState) -> dict:
    approved = Approval.model_validate(interrupt(state["search_plan"]))
    plan = SearchPlan(title_query=approved.titles[0], **approved.model_dump())
    return {"search_plan": plan.model_dump(), "search_error": None}


def load_sample_postings(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    sample_key = (plan.title_query.casefold(), plan.location.casefold())
    postings = SAMPLE_POSTINGS.get(sample_key, [])
    return {"postings": [list(skills) for skills in postings], "source": "sample"}


def search_adzuna(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    if plan.country is None:
        raise ValueError("An Adzuna search requires a country")
    postings = {}
    attempts = []
    notices = list(state["notices"])
    titles = list(plan.titles)
    for days in LOOKBACK_WINDOWS:
        if days > plan.max_days:
            break
        # Only the first tool selection needs a model. All subsequent calls
        # exhaust the approved titles and windows in a predictable order.
        for index in range(len(titles)):
            search_tool = make_adzuna_tool(
                plan.country, plan.location, days, plan.target_postings - len(postings), set(postings),
            )
            source = "planned"
            if not attempts:
                selected = choose_search_title(search_tool, {
                    "approved_titles": titles.copy(),
                    "location": plan.location,
                    "country": plan.country,
                })
                if selected in titles:
                    titles.remove(selected)
                    titles.insert(0, selected)
                    source = "model"
                else:
                    notices.append("OpenRouter could not select a tool call. I used the approved search order.")

            title = titles[index]
            try:
                results = search_tool.invoke({"title": title})
            except AdzunaError as error:
                return {"search_error": (error.status_code, str(error))}
            postings.update(results.postings)
            if results.error and not postings:
                return {"search_error": (results.error.status_code, str(results.error))}
            attempts.append(SearchAttempt(
                title_query=title,
                lookback_days=days,
                query_source=source,
                new_relevant_postings=len(results.postings),
                error=str(results.error) if results.error else None,
            ).model_dump())
            if results.error or len(postings) >= plan.target_postings:
                break
        if attempts[-1]["error"] or len(postings) >= plan.target_postings:
            break
    return {"search_attempts": attempts, "postings": list(postings.values()), "notices": notices}


def dispatch_batches(state: RunState) -> list[Send] | Literal["build_brief", "review_plan"]:
    if state.get("search_error"):
        return "review_plan"
    if not state["postings"]:
        return "build_brief"
    return [
        Send("analyze_batch", {"postings": list(batch)})
        for batch in batched(state["postings"], ANALYSIS_BATCH_SIZE)
    ]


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
    notices = list(state["notices"])
    if posting_count and source == "adzuna" and brief.summary_source == "template":
        notices.append("OpenRouter could not summarize the results. Showing the posting counts directly.")
    return {"brief": brief.model_dump(), "notices": notices}


builder = StateGraph(RunState)
builder.add_node("assess_scope", assess_scope)
builder.add_node("clarify", clarify)
builder.add_node("plan_search", plan_search)
builder.add_node("review_plan", review_plan)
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
    lambda state: "review_plan" if state["source"] == "adzuna" else "load_sample_postings",
    ["review_plan", "load_sample_postings"],
)
builder.add_conditional_edges(
    "load_sample_postings", dispatch_batches, ["analyze_batch", "build_brief"]
)
builder.add_edge("review_plan", "search_adzuna")
builder.add_conditional_edges(
    "search_adzuna", dispatch_batches, ["analyze_batch", "build_brief", "review_plan"]
)
builder.add_edge("analyze_batch", "build_brief")
builder.add_edge("build_brief", END)
workflow = builder.compile(checkpointer=InMemorySaver())
# Serialize competing resumes for one thread without blocking unrelated live searches.
resume_locks = [Lock() for _ in range(128)]

router = APIRouter(prefix="/api/runs")


def run_response(thread_id: str, state: RunState) -> RunResponse:
    if state.get("search_error"):
        status_code, message = state["search_error"]
        raise HTTPException(status_code, message)
    questions = state["questions"]
    plan = state.get("search_plan")
    status = "completed" if "brief" in state else "needs_approval"
    return RunResponse(
        thread_id=thread_id,
        status="needs_clarification" if questions else status,
        notices=state["notices"],
        questions=[Question.model_validate(question) for question in questions],
        search_plan=SearchPlan.model_validate(plan) if plan is not None else None,
        search_attempts=[SearchAttempt.model_validate(item) for item in state.get("search_attempts", [])],
        brief=MarketBrief.model_validate(state["brief"]) if "brief" in state else None,
    )


@router.post("")
def start_run(request: ChatRequest | HiringRequest) -> RunResponse:
    thread_id = str(uuid4())
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    if isinstance(request, ChatRequest):
        initial = {"request": {}, "source": request.source, "message": request.message, "chat": True}
    else:
        initial = {
            "request": request.model_dump(exclude_none=True),
            "source": "adzuna" if request.country else "sample",
            "chat": False,
        }
    state = workflow.invoke(initial, config)
    return run_response(thread_id, state)


def continue_run(thread_id: str, payload: Approval | ChatAnswer | ClarificationAnswers) -> RunResponse:
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    with resume_locks[hash(thread_id) % len(resume_locks)]:
        snapshot = workflow.get_state(config)
        if not snapshot.values:
            raise HTTPException(404, "Run not found")
        expected = "review_plan" if isinstance(payload, Approval) else "clarify"
        if not snapshot.interrupts or expected not in snapshot.next:
            raise HTTPException(409, "Run is not waiting for this action")
        updates = payload.model_dump(exclude_none=True)
        if expected == "clarify":
            pending = {question["field"] for question in snapshot.values["questions"]}
            if snapshot.values["chat"]:
                pending = {"message"}
            if not updates or not updates.keys() <= pending:
                raise HTTPException(422, "Provide answers for the pending clarification fields")
        state = workflow.invoke(Command(resume=updates), config)
    return run_response(thread_id, state)


@router.post("/{thread_id}/resume")
def resume_run(thread_id: str, answers: ChatAnswer | ClarificationAnswers) -> RunResponse:
    return continue_run(thread_id, answers)


@router.post("/{thread_id}/approve")
def approve_run(thread_id: str, plan: Approval) -> RunResponse:
    return continue_run(thread_id, plan)

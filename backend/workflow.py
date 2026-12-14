from datetime import UTC, date, datetime, timedelta
from itertools import batched
from operator import add
from threading import Lock
from typing import Annotated, Literal, TypedDict
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.adzuna import COUNTRY_CURRENCY, AdzunaError, Country, make_adzuna_tool
from backend.analysis import (
    build_fallback_summary,
    build_hiring_outlook,
    build_insights,
    build_recommendations,
    compute_compensation_metrics,
    compute_demand_metrics,
    merge_skill_counts,
)
from backend.brief import (
    ClarificationRecord,
    JobPosting,
    MarketBrief,
    PostingEvidence,
    PostingSource,
    RunNotes,
    SkillExtractionMethod,
    brief_filename,
    render_markdown,
)
from backend.intake import Intent, Message, Question, Text, assess_intent, fallback_intent, interpret
from backend.model import choose_search_title, extract_batch_skills, summarize_brief
from backend.skills import extract_keyword_skills

ANALYSIS_BATCH_SIZE = 15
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


class RunResponse(BaseModel):
    thread_id: str
    status: Literal["needs_clarification", "needs_approval", "completed"]
    notices: list[str] = []
    questions: list[Question] = []
    search_plan: SearchPlan | None = None
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief | None = None
    brief_markdown: str | None = None


class RunState(TypedDict, total=False):
    request: dict
    message: str
    chat: bool
    notices: list[str]
    questions: list[dict[str, str]]
    clarification_log: list[dict[str, str]]
    search_plan: dict
    search_error: tuple[int, str] | None
    search_attempts: list[dict[str, str | int | None]]
    postings: list[dict]
    source: PostingSource
    batch_extractions: Annotated[list[dict], add]
    brief: dict


def _sample_postings(today: date) -> dict[tuple[str, str], list[JobPosting]]:
    return {
        ("data analyst", "bangalore"): [
            JobPosting(
                source_id="sample-da-1",
                title="Data Analyst",
                employer="Apex Analytics (Sample)",
                posted_at=(today - timedelta(days=2)).isoformat(),
                description="Build dashboards using SQL, Python, Tableau, Postgres, and Excel.",
                source_url="https://example.com/sample/da-1",
                salary_min=1100000,
                salary_max=1300000,
                salary_currency="INR",
                salary_period="annual",
            ),
            JobPosting(
                source_id="sample-da-2",
                title="Senior Data Analyst",
                employer="Apex Analytics (Sample)",
                posted_at=(today - timedelta(days=6)).isoformat(),
                description="Own BI reporting with SQL, Microsoft Excel, PostgreSQL, and Power BI.",
                source_url="https://example.com/sample/da-2",
                salary_min=1400000,
                salary_max=1700000,
                salary_currency="INR",
                salary_period="annual",
            ),
            JobPosting(
                source_id="sample-da-3",
                title="Product Data Analyst",
                employer="Northstar Retail (Sample)",
                posted_at=(today - timedelta(days=18)).isoformat(),
                description="Analyze product funnels using SQL, Python, PowerBI, and A/B Testing.",
                source_url="https://example.com/sample/da-3",
                salary_min=950000,
                salary_max=1150000,
                salary_currency="INR",
                salary_period="annual",
            ),
        ],
        ("civil engineer", "dallas"): [
            JobPosting(
                source_id="sample-ce-1",
                title="Civil Engineer",
                employer="LoneStar Infrastructure (Sample)",
                posted_at=(today - timedelta(days=4)).isoformat(),
                description="Design municipal roads with AutoCAD, Civil 3D, and Site Planning.",
                source_url="https://example.com/sample/ce-1",
                salary_min=85000,
                salary_max=102000,
                salary_currency="USD",
                salary_period="annual",
            ),
            JobPosting(
                source_id="sample-ce-2",
                title="Civil Engineer II",
                employer="Brazos Builders (Sample)",
                posted_at=(today - timedelta(days=14)).isoformat(),
                description="Lead AutoCAD drafting and Project Management for commercial sites.",
                source_url="https://example.com/sample/ce-2",
                salary_min=92000,
                salary_max=110000,
                salary_currency="USD",
                salary_period="annual",
            ),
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
    pending = state["questions"]
    answers = interrupt(pending)
    log = list(state.get("clarification_log", []))
    if state["chat"]:
        reply = answers["message"]
        for question in pending:
            log.append({"field": question["field"], "question": question["prompt"], "answer": reply})
        return {"message": reply, "clarification_log": log}

    for question in pending:
        field = question["field"]
        if field in answers and answers[field] is not None:
            log.append({"field": field, "question": question["prompt"], "answer": str(answers[field])})
    return {"request": state["request"] | answers, "clarification_log": log}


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
    postings = _sample_postings(datetime.now(UTC).date()).get(sample_key, [])
    return {"postings": [posting.model_dump() for posting in postings], "source": "sample"}


def search_adzuna(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    if plan.country is None:
        raise ValueError("An Adzuna search requires a country")
    postings: dict[str, JobPosting] = {}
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
    return {
        "search_attempts": attempts,
        "postings": [posting.model_dump() for posting in postings.values()],
        "notices": notices,
    }


def dispatch_batches(state: RunState) -> list[Send] | Literal["build_brief", "review_plan"]:
    if state.get("search_error"):
        return "review_plan"
    if not state["postings"]:
        return "build_brief"
    return [
        Send("analyze_batch", {
            "postings": list(batch),
            "source": state["source"],
            "batch_index": index + 1,
        })
        for index, batch in enumerate(batched(state["postings"], ANALYSIS_BATCH_SIZE))
    ]


def analyze_batch(state: dict) -> dict:
    postings = [JobPosting.model_validate(item) for item in state["postings"]]
    source: PostingSource = state.get("source", "sample")
    batch_index = int(state.get("batch_index", 1))

    if source == "adzuna":
        extracted, error_reason = extract_batch_skills([posting.model_dump() for posting in postings])
        if extracted is not None:
            return {
                "batch_extractions": [{
                    "batch_index": batch_index,
                    "posting_skills": extracted,
                    "used_fallback": False,
                    "fallback_reason": None,
                }]
            }
        fallback = {
            posting.source_id: extract_keyword_skills(posting.title, posting.description)
            for posting in postings
        }
        return {
            "batch_extractions": [{
                "batch_index": batch_index,
                "posting_skills": fallback,
                "used_fallback": True,
                "fallback_reason": error_reason or "OpenRouter skill extraction unavailable; used keyword fallback.",
            }]
        }

    sample_skills = {
        posting.source_id: extract_keyword_skills(posting.title, posting.description)
        for posting in postings
    }
    return {
        "batch_extractions": [{
            "batch_index": batch_index,
            "posting_skills": sample_skills,
            "used_fallback": False,
            "fallback_reason": None,
        }]
    }


def build_brief(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    source: PostingSource = state["source"]
    attempts = state.get("search_attempts", [])
    notices = list(state.get("notices", []))

    # Deduplicate postings defensively by source_id while preserving order.
    deduped_postings: list[JobPosting] = []
    seen_ids: set[str] = set()
    for raw in state.get("postings", []):
        posting = JobPosting.model_validate(raw)
        if posting.source_id not in seen_ids:
            seen_ids.add(posting.source_id)
            deduped_postings.append(posting)

    # Merge batch skill extractions keyed by posting ID.
    extractions = state.get("batch_extractions", [])
    merged_raw_skills: dict[str, list[str]] = {}
    fallback_reasons: list[str] = []
    llm_batches = 0
    fallback_batches = 0
    for batch in extractions:
        for posting_id, skills in batch.get("posting_skills", {}).items():
            merged_raw_skills.setdefault(posting_id, []).extend(skills)
        if batch.get("used_fallback"):
            fallback_batches += 1
            reason = batch.get("fallback_reason")
            if reason and reason not in fallback_reasons:
                fallback_reasons.append(reason)
        else:
            llm_batches += 1

    if not deduped_postings:
        skill_method: SkillExtractionMethod = "none"
    elif source == "sample":
        skill_method = "keyword_sample"
    elif fallback_batches == 0:
        skill_method = "llm"
    elif llm_batches == 0:
        skill_method = "keyword_fallback"
    else:
        skill_method = "mixed"

    if fallback_batches > 0 and source == "adzuna":
        notice = "OpenRouter could not extract skills for all batches. Used keyword extraction fallback."
        if notice not in notices:
            notices.append(notice)

    analysis_window_days = max(
        (int(attempt["lookback_days"]) for attempt in attempts),
        default=plan.lookback_days if source == "sample" else plan.max_days,
    )
    default_currency = COUNTRY_CURRENCY.get(plan.country) if plan.country else None

    demand = compute_demand_metrics(
        deduped_postings,
        source=source,
        target_postings=plan.target_postings,
        analysis_window_days=analysis_window_days,
    )
    compensation = compute_compensation_metrics(
        deduped_postings,
        default_currency=default_currency,
    )
    top_skills, skills_dict, skills_by_posting = merge_skill_counts(deduped_postings, merged_raw_skills)
    postings_with_skills = sum(1 for skills in skills_by_posting.values() if skills)
    has_search_error = any(attempt.get("error") for attempt in attempts)

    insights = build_insights(
        demand,
        compensation,
        top_skills,
        postings_with_skills=postings_with_skills,
        skill_method=skill_method,
        has_search_error=has_search_error,
    )
    recommendations = build_recommendations(plan.titles, attempts, top_skills, compensation)
    outlook = build_hiring_outlook(demand, top_skills)

    # Assemble traceable run notes.
    clarifications = [
        ClarificationRecord.model_validate(item)
        for item in state.get("clarification_log", [])
    ]
    country_suffix = f" ({plan.country.upper()})" if plan.country else ""
    search_scope = (
        f"Titles: {', '.join(plan.titles)}; Location: {plan.location}{country_suffix}; "
        f"Window: up to {plan.max_days} days; Target: {plan.target_postings} unique postings."
    )
    search_expansions: list[str] = []
    previous_days: int | None = None
    for attempt in attempts:
        days = int(attempt["lookback_days"])
        prefix = f"Widened to {days}-day window" if previous_days and days > previous_days else f"{days}-day window"
        previous_days = days
        line = (
            f"{prefix} ({attempt['title_query']}, {attempt['query_source']}): "
            f"{attempt['new_relevant_postings']} new relevant posting(s)"
        )
        if attempt.get("error"):
            line += f" [error: {attempt['error']}]"
        search_expansions.append(line)

    data_gaps: list[str] = []
    if demand.posting_shortfall > 0:
        data_gaps.append(
            f"Retrieved {demand.posting_count} unique posting(s), falling {demand.posting_shortfall} short of the {plan.target_postings} target."
        )
    if demand.recency.undated_postings > 0:
        data_gaps.append(f"{demand.recency.undated_postings} posting(s) were missing valid posting dates.")
    missing_employers = demand.posting_count - demand.known_employer_count
    if missing_employers > 0:
        data_gaps.append(f"{missing_employers} posting(s) were missing employer names.")
    if compensation.withheld_reason:
        data_gaps.append(f"Compensation benchmark withheld: {compensation.withheld_reason}")
    if has_search_error:
        for attempt in attempts:
            if attempt.get("error"):
                data_gaps.append(
                    f"Partial search error on '{attempt['title_query']}' ({attempt['lookback_days']}d): {attempt['error']}"
                )
    for reason in fallback_reasons:
        data_gaps.append(reason)

    assumptions: list[str] = [
        "Only listings whose title contains every token of the approved query are counted as relevant.",
        "Postings are deduplicated by source ID across pages, titles, and lookback windows; each normalized skill is counted at most once per posting.",
        "Hiring outlook is directional because job postings measure employer demand rather than direct candidate supply.",
        *compensation.conversion_assumptions,
    ]
    if source == "sample":
        assumptions.append("Sample postings are fictional fixture records analyzed locally without API credentials.")

    run_notes = RunNotes(
        clarifications=clarifications,
        search_scope=search_scope,
        search_expansions=search_expansions,
        postings_analyzed=demand.posting_count,
        skill_extraction_method=skill_method,
        data_gaps=data_gaps,
        assumptions=assumptions,
    )

    evidence_postings = [
        PostingEvidence(
            source_id=posting.source_id,
            title=posting.title,
            employer=posting.employer,
            posted_at=posting.posted_at,
            source_url=posting.source_url,
            salary_min=posting.salary_min,
            salary_max=posting.salary_max,
            salary_currency=posting.salary_currency,
            salary_period=posting.salary_period,
            salary_is_predicted=posting.salary_is_predicted,
            skills=skills_by_posting.get(posting.source_id, []),
        )
        for posting in deduped_postings
    ]

    role = plan.title_query
    location = plan.location
    summary = build_fallback_summary(role, location, demand, compensation, top_skills, outlook)
    summary_source: Literal["template", "llm"] = "template"

    if demand.posting_count > 0:
        llm_summary = summarize_brief({
            "role": role,
            "location": location,
            "source": source,
            "analysis_window_days": analysis_window_days,
            "posting_count": demand.posting_count,
            "target_postings": plan.target_postings,
            "top_employers": [emp.model_dump() for emp in demand.top_employers[:3]],
            "top_skills": [item.model_dump() for item in top_skills[:5]],
            "compensation": {
                "disclosure_rate": compensation.disclosure_rate,
                "comparable_count": compensation.comparable_count,
                "currency": compensation.currency,
                "median": compensation.median,
                "p25": compensation.p25,
                "p75": compensation.p75,
                "withheld_reason": compensation.withheld_reason,
            },
            "hiring_outlook": outlook.model_dump(),
        })
        if llm_summary:
            summary = llm_summary
            summary_source = "llm"

    if demand.posting_count > 0 and source == "adzuna" and summary_source == "template":
        notices.append("OpenRouter could not summarize the results. Showing the deterministic brief summary.")

    brief = MarketBrief(
        role=role,
        location=location,
        source=source,
        posting_count=demand.posting_count,
        posting_shortfall=demand.posting_shortfall,
        skills=skills_dict,
        summary=summary,
        summary_source=summary_source,
        analysis_window_days=analysis_window_days,
        demand=demand,
        compensation=compensation,
        top_skills=top_skills,
        insights=insights,
        recommendations=recommendations,
        hiring_outlook=outlook,
        run_notes=run_notes,
        evidence_postings=evidence_postings,
    )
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


def configure_checkpointer(checkpointer: BaseCheckpointSaver) -> None:
    global workflow
    workflow = builder.compile(checkpointer=checkpointer)


# Serialize competing resumes for one thread without blocking unrelated live searches.
resume_locks = [Lock() for _ in range(128)]

router = APIRouter(prefix="/api/runs")


def run_response(thread_id: str, state: RunState) -> RunResponse:
    if state.get("search_error"):
        status_code, message = state["search_error"]
        raise HTTPException(status_code, message)
    questions = state["questions"]
    plan = state.get("search_plan")
    brief = MarketBrief.model_validate(state["brief"]) if "brief" in state else None
    status = "completed" if brief is not None else "needs_approval"
    return RunResponse(
        thread_id=thread_id,
        status="needs_clarification" if questions else status,
        notices=state["notices"],
        questions=[Question.model_validate(question) for question in questions],
        search_plan=SearchPlan.model_validate(plan) if plan is not None else None,
        search_attempts=[SearchAttempt.model_validate(item) for item in state.get("search_attempts", [])],
        brief=brief,
        brief_markdown=render_markdown(brief) if brief is not None else None,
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


@router.get("/{thread_id}")
def get_run(thread_id: str) -> RunResponse:
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = workflow.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "Run not found")
    return run_response(thread_id, snapshot.values)


@router.post("/{thread_id}/resume")
def resume_run(thread_id: str, answers: ChatAnswer | ClarificationAnswers) -> RunResponse:
    return continue_run(thread_id, answers)


@router.post("/{thread_id}/approve")
def approve_run(thread_id: str, plan: Approval) -> RunResponse:
    return continue_run(thread_id, plan)


def _get_completed_brief(thread_id: str) -> MarketBrief:
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = workflow.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "Run not found")
    if "brief" not in snapshot.values:
        raise HTTPException(409, "Run has not completed yet")
    return MarketBrief.model_validate(snapshot.values["brief"])


@router.get("/{thread_id}/export/json")
def export_brief_json(thread_id: str) -> Response:
    brief = _get_completed_brief(thread_id)
    return Response(
        content=brief.model_dump_json(indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{brief_filename(brief, "json")}"'},
    )


@router.get("/{thread_id}/export/markdown")
def export_brief_markdown(thread_id: str) -> Response:
    brief = _get_completed_brief(thread_id)
    return Response(
        content=render_markdown(brief),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{brief_filename(brief, "md")}"'},
    )

import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from queue import Queue
from threading import Lock, Thread
from typing import Annotated, Any, Literal, TypedDict
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command, Send, interrupt
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.adzuna import COUNTRY_CURRENCY, AdzunaError, Country, make_adzuna_tool
from backend.analysis import (
    build_hiring_outlook,
    parse_posting_date,
    permitted_outlooks,
    can_use_recency,
    build_insights,
    build_recommendations,
    compute_compensation_metrics,
    compute_demand_metrics,
    merge_skill_counts,
)
from backend.brief import (
    ClarificationRecord,
    HiringOutlook,
    JobPosting,
    MarketBrief,
    PostingEvidence,
    PlanSnapshot,
    SalaryCalculation,
    PostingSource,
    RunNotes,
    SkillExtractionMethod,
    WorkArrangement,
    brief_filename,
    render_markdown,
)
from backend.followup import answer_followup, classify_followup, extract_window_override
from backend.intake import (
    CurrencyCode,
    Intent,
    Message,
    Question,
    Text,
    assess_intent,
    interpret,
    normalize_currency,
    normalize_work_arrangement,
)
from backend.model import (
    LLMFailedError,
    MAX_MODEL_ATTEMPTS,
    ModelSettings,
    analysis_batches,
    build_model_override,
    choose_search_title,
    extract_batch_skills,
    model_settings,
    plan_broadening,
    plan_search_llm,
    summarize_brief,
    use_model_override,
    validate_search_location,
)
from backend.relevance import best_title, classify_ambiguous, conflicts, identity_keys, words
from backend.skills import support_for

MAX_AMBIGUOUS_PER_WINDOW = 30
ANALYSIS_CONCURRENCY = 2
LOOKBACK_WINDOWS = (30, 60, 90)
PREFERENCES_KEY = "defaults"
_USER_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
logger = logging.getLogger(__name__)


def _emit_progress(event: dict[str, Any]) -> None:
    try:
        writer = get_stream_writer()
    except RuntimeError:
        return
    if writer is not None:
        writer(event)


def _sse_frame(event: str, payload: str) -> str:
    return f"event: {event}\ndata: {payload}\n\n"


def _resolve_user_id(raw: str | None) -> str:
    if not raw:
        return "default"
    cleaned = raw.strip()
    return cleaned if _USER_ID_RE.match(cleaned) else "default"


def _prefs_namespace(user_id: str) -> tuple[str, str]:
    return ("preferences", user_id)


def _threads_namespace(user_id: str) -> tuple[str, str]:
    return ("threads", user_id)


def _derive_thread_title(response: "RunResponse") -> str:
    if response.artifacts:
        return response.artifacts[-1].title
    if response.search_plan:
        return f"{response.search_plan.title_query} — {response.search_plan.location}"
    for turn in response.history:
        if turn.sender == "user" and turn.text.strip():
            text = " ".join(turn.text.split())
            return text[:60] + ("…" if len(text) > 60 else "")
    return "Market research"


def _record_thread_summary(user_id: str, response: "RunResponse") -> None:
    summary = ThreadSummary(
        thread_id=response.thread_id,
        title=_derive_thread_title(response),
        status=response.status,
        source=response.source,
        artifact_count=len(response.artifacts),
        updated_at=datetime.now(UTC).isoformat(),
    )
    _active_store.put(_threads_namespace(user_id), response.thread_id, summary.model_dump())


def _list_thread_summaries(user_id: str, limit: int = 25) -> list["ThreadSummary"]:
    items = _active_store.search(_threads_namespace(user_id), limit=limit)
    summaries: list[ThreadSummary] = []
    for item in items:
        if isinstance(item.value, dict):
            try:
                summaries.append(ThreadSummary.model_validate(item.value))
            except ValueError:
                continue
    summaries.sort(key=lambda item: item.updated_at, reverse=True)
    return summaries[:limit]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatRequest(InputModel):
    message: Message
    source: PostingSource = "adzuna"
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None

    @field_validator("seniority", mode="before")
    @classmethod
    def _coerce_seniority(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class ChatAnswer(InputModel):
    message: Message


class FollowUpRequest(InputModel):
    request_id: Text | None = None
    message: Message
    active_artifact_id: str | None = None


class HiringRequest(InputModel):
    role: Text | None = None
    location: Text | None = None
    country: Country | None = None
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None
    source: PostingSource | None = None

    @field_validator("role", "location", "seniority", mode="before")
    @classmethod
    def _coerce_blank_text(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _require_role_or_location(self) -> "HiringRequest":
        if not self.role and not self.location:
            raise ValueError("Provide a job role or location")
        return self

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class ClarificationAnswers(InputModel):
    role: Text | None = None
    location: Text | None = None
    country: Text | None = None


class Approval(InputModel):
    titles: list[Text] = Field(min_length=1, max_length=5)
    location: Text
    country: Country
    max_days: Literal[30, 60, 90]
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None

    @field_validator("seniority", mode="before")
    @classmethod
    def _coerce_seniority(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("titles")
    @classmethod
    def unique_titles(cls, titles: list[str]) -> list[str]:
        if len({title.casefold() for title in titles}) != len(titles):
            raise ValueError("Each job title must be different")
        if any(not any(char.isalnum() for char in title) for title in titles):
            raise ValueError("Enter a job title with letters or numbers")
        return titles

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class UserPreferences(InputModel):
    preferred_currency: CurrencyCode | None = None
    work_arrangement: WorkArrangement | None = None
    max_days: Literal[30, 60, 90] | None = None

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class SearchPlan(BaseModel):
    title_query: Text
    titles: list[Text]
    location: Text
    country: Country | None = None
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None
    lookback_days: Literal[30] = 30
    max_days: Literal[30, 60, 90] = 90
    target_postings: Literal[200] = 200
    rationale: str | None = None


class SearchAttempt(BaseModel):
    title_query: str
    lookback_days: int
    query_source: Literal["model", "planned"]
    new_relevant_postings: int
    api_total_count: int | None = None
    error: str | None = None


class ConversationTurn(BaseModel):
    sender: Literal["user", "assistant"]
    text: str
    artifact_id: str | None = None


class BriefArtifact(BaseModel):
    original_request: dict | None = None
    approved_plan: SearchPlan | None = None
    id: str
    version: int
    title: str
    created_at: str
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief
    brief_markdown: str


class ThreadSummary(BaseModel):
    thread_id: str
    title: str
    status: Literal["needs_clarification", "needs_approval", "completed"]
    source: PostingSource = "adzuna"
    artifact_count: int = 0
    updated_at: str


class RunResponse(BaseModel):
    thread_id: str
    status: Literal["needs_clarification", "needs_approval", "completed"]
    source: PostingSource = "adzuna"
    history: list[ConversationTurn] = []
    notices: list[str] = []
    questions: list[Question] = []
    search_plan: SearchPlan | None = None
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief | None = None
    brief_markdown: str | None = None
    artifacts: list[BriefArtifact] = []
    active_artifact_id: str | None = None


def _merge_batch_extractions(existing: list[dict] | None, update: list[dict] | None) -> list[dict]:
    if update is None:
        return []
    return [*(existing or []), *update]


class RunState(TypedDict, total=False):
    user_id: str
    phase: Literal["clarification", "approval", "completed"]
    window_override: Literal[30, 60, 90] | None
    request: dict
    message: str
    chat: bool
    history: list[dict[str, Any]]
    notices: list[str]
    applied_preferences: list[str]
    questions: list[dict[str, Any]]
    clarification_log: list[dict[str, str]]
    search_plan: dict
    proposed_search: dict | None
    approved_search: dict | None
    llm_error: tuple[int, str] | None
    search_error: tuple[int, str] | None
    search_attempts: list[dict[str, str | int | None]]
    postings: list[dict]
    candidates: list[dict]
    expansion_count: int
    broadening_notes: list[str]
    seen_ids: list[str]
    title_matches: dict[str, str]
    exclusions: dict[str, int]
    source: PostingSource
    batch_extractions: Annotated[list[dict], _merge_batch_extractions]
    brief: dict
    draft_brief: dict | None
    artifacts: list[dict[str, Any]]
    active_artifact_id: str | None
    followup_requests: dict[str, dict]
    clarification_rounds: int
    clarify_rollback: dict[str, Any] | None
    followup_rollback: dict[str, Any] | None
    followup_message: str
    followup_action: Literal["qa", "refine_search"] | None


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


def _load_user_preferences(store: BaseStore, user_id: str) -> UserPreferences:
    item = store.get(_prefs_namespace(user_id), PREFERENCES_KEY)
    if not item or not isinstance(item.value, dict):
        return UserPreferences()
    try:
        return UserPreferences.model_validate(item.value)
    except ValueError:
        return UserPreferences()


def _save_user_preferences(
    store: BaseStore,
    user_id: str,
    *,
    preferred_currency: str | None = None,
    work_arrangement: WorkArrangement | None = None,
    max_days: Literal[30, 60, 90] | None = None,
) -> None:
    current = _load_user_preferences(store, user_id)
    updated = UserPreferences(
        preferred_currency=normalize_currency(preferred_currency) or current.preferred_currency,
        work_arrangement=normalize_work_arrangement(work_arrangement) or current.work_arrangement,
        max_days=max_days if max_days is not None else current.max_days,
    )
    if updated != current:
        store.put(_prefs_namespace(user_id), PREFERENCES_KEY, updated.model_dump(exclude_none=True))


def _llm_failed(stage: str, detail: str | None = None) -> tuple[int, str]:
    if model_settings() is None:
        return (502, "LLM failed: No LLM API key is configured. Add your API key and retry.")
    if detail:
        return (502, f"LLM failed: {detail}. Please retry.")
    return (502, f"LLM failed: {stage} failed after {MAX_MODEL_ATTEMPTS} attempts. Please retry.")


def assess_scope(state: RunState) -> dict:
    previous = state["request"]
    live = state["source"] == "adzuna"
    pending = state.get("questions", [])
    notices = list(state.get("notices", []))
    history = list(state.get("history", []))
    if state["chat"]:
        message = state["message"]
        intent = interpret({"previous": previous, "pending": pending, "message": message})
    elif live:
        structured_parts = [
            f"{key}: {value}"
            for key, value in previous.items()
            if value is not None and key != "variants"
        ]
        intent = interpret({"previous": previous, "pending": pending, "message": "; ".join(structured_parts)})
    else:
        intent = Intent.model_validate(previous)

    if intent is None:
        if pending and state.get("clarify_rollback"):
            rollback = state["clarify_rollback"]
            return {
                "history": rollback["history"],
                "clarification_log": rollback["clarification_log"],
                "clarification_rounds": rollback["clarification_rounds"],
                "request": rollback["request"],
                "clarify_rollback": None,
                "questions": pending,
                "phase": "clarification",
                "llm_error": _llm_failed("request interpretation"),
            }
        if state.get("artifacts") and state.get("followup_rollback"):
            rollback = state["followup_rollback"]
            return {
                "history": rollback["history"],
                "followup_requests": rollback["followup_requests"],
                "followup_rollback": None,
                "phase": "completed",
                "llm_error": _llm_failed("search refinement"),
            }
        raise LLMFailedError(_llm_failed("request interpretation")[1])

    questions = assess_intent(intent, live)
    for question in questions:
        question["prompt"] = question["prompt"][:200]
    if questions and state.get("clarification_rounds", 0) >= 3:
        examples = {
            "role": "Enter a specific title, e.g. Civil Engineer or Software Engineer.",
            "location": "Enter a city, or specify the whole region, e.g. all of Texas.",
            "country": "Enter the country code, e.g. US, GB or IN.",
        }
        for question in questions:
            question["prompt"] = examples[question["field"]]
            question["choices"] = {
                "role": ["Civil Engineer", "Software Engineer", "Data Analyst"],
                "location": [f"all of {intent.location}"] if intent.location and len(intent.location) <= 193 else [],
                "country": ["US", "GB", "IN"],
            }[question["field"]]
    if questions:
        prompt_text = " ".join(item["prompt"] for item in questions)
        history.append({"sender": "assistant", "text": prompt_text})
        return {
            "phase": "clarification",
            "request": intent.model_dump(exclude={"questions"}, exclude_none=True),
            "questions": questions,
            "notices": notices,
            "history": history,
            "llm_error": None,
            "clarify_rollback": None,
            "followup_rollback": None,
        }
    return {
        "phase": "approval",
        "request": intent.model_dump(exclude={"questions"}, exclude_none=True),
        "questions": [],
        "notices": notices,
        "history": history,
        "llm_error": None,
    }


def clarify(state: RunState) -> dict:
    pending = state["questions"]
    answers = interrupt(pending)
    rollback = {
        "history": list(state.get("history", [])),
        "clarification_log": list(state.get("clarification_log", [])),
        "clarification_rounds": state.get("clarification_rounds", 0),
        "request": dict(state.get("request", {})),
        "questions": list(pending),
    }
    rounds = rollback["clarification_rounds"] + 1
    log = list(rollback["clarification_log"])
    history = list(rollback["history"])
    if "message" in answers:
        reply = answers["message"]
        for question in pending:
            log.append({"field": question["field"], "question": question["prompt"], "answer": reply})
        history.append({"sender": "user", "text": reply})
        return {
            "chat": True,
            "clarification_rounds": rounds,
            "message": reply,
            "clarification_log": log,
            "history": history,
            "clarify_rollback": rollback,
            "llm_error": None,
            "search_error": None,
        }

    answer_parts: list[str] = []
    for question in pending:
        field = question["field"]
        if field in answers and answers[field] is not None:
            log.append({"field": field, "question": question["prompt"], "answer": str(answers[field])})
            answer_parts.append(str(answers[field]))
    if answer_parts:
        history.append({"sender": "user", "text": ", ".join(answer_parts)})
    return {
        "clarification_rounds": rounds,
        "request": state["request"] | answers,
        "clarification_log": log,
        "history": history,
        "clarify_rollback": rollback,
        "llm_error": None,
        "search_error": None,
    }


def plan_search(state: RunState, *, store: BaseStore) -> dict:
    intent = Intent.model_validate(state["request"])
    user_id = state.get("user_id", "default")
    saved = _load_user_preferences(store, user_id) if state["source"] == "adzuna" else UserPreferences()
    applied_preferences: list[str] = []

    preferred_currency = intent.preferred_currency
    if preferred_currency is None and saved.preferred_currency:
        preferred_currency = saved.preferred_currency
        applied_preferences.append(
            f"Applied remembered preferred currency ({preferred_currency}) from cross-run preferences."
        )

    work_arrangement = intent.work_arrangement
    if not work_arrangement and saved.work_arrangement and state["source"] == "adzuna":
        work_arrangement = saved.work_arrangement
        applied_preferences.append(f"Applied remembered work arrangement ({work_arrangement}).")

    raw_override = state.get("window_override")
    window_override = raw_override if raw_override in LOOKBACK_WINDOWS else None
    remembered_max_days = saved.max_days if saved.max_days in LOOKBACK_WINDOWS else None
    if window_override is None and remembered_max_days is not None and state["source"] == "adzuna":
        applied_preferences.append(
            f"Applied remembered maximum search window ({remembered_max_days} days) from cross-run preferences."
        )

    draft = plan_search_llm({
        "source": state["source"],
        "role": intent.role,
        "location": intent.location,
        "country": intent.country if state["source"] == "adzuna" else None,
        "seniority": intent.seniority,
        "work_arrangement": work_arrangement,
        "preferred_currency": preferred_currency,
        "candidate_variants": intent.variants,
        "remembered_max_days": remembered_max_days,
        "window_override": window_override,
    })
    if draft is None:
        if state.get("clarify_rollback"):
            rollback = state["clarify_rollback"]
            return {
                "history": rollback["history"],
                "clarification_log": rollback["clarification_log"],
                "clarification_rounds": rollback["clarification_rounds"],
                "request": rollback["request"],
                "questions": rollback.get("questions", state.get("questions", [])),
                "clarify_rollback": None,
                "followup_rollback": None,
                "phase": "clarification",
                "llm_error": _llm_failed("search planning"),
            }
        if state.get("artifacts") and state.get("followup_rollback"):
            rollback = state["followup_rollback"]
            return {
                "history": rollback["history"],
                "followup_requests": rollback["followup_requests"],
                "clarify_rollback": None,
                "followup_rollback": None,
                "phase": "completed",
                "llm_error": _llm_failed("search planning"),
            }
        raise LLMFailedError(_llm_failed("search planning")[1])

    plan = SearchPlan(
        title_query=draft.titles[0],
        titles=draft.titles,
        location=intent.location,
        country=intent.country if state["source"] == "adzuna" else None,
        seniority=intent.seniority,
        work_arrangement=work_arrangement,
        preferred_currency=preferred_currency,
        max_days=draft.max_days,
        rationale=draft.rationale,
    )
    return {
        "phase": "approval" if state["source"] == "adzuna" else "completed",
        "search_plan": plan.model_dump(),
        "proposed_search": plan.model_dump(),
        "approved_search": None,
        "applied_preferences": applied_preferences,
        "window_override": None,
        "batch_extractions": None,
        "draft_brief": None,
        "llm_error": None,
        "search_error": None,
        "clarify_rollback": None,
        "followup_rollback": None,
    }


def review_plan(state: RunState, *, store: BaseStore) -> dict:
    approved = Approval.model_validate(interrupt(state["search_plan"]))
    user_id = state.get("user_id", "default")
    _save_user_preferences(
        store,
        user_id,
        preferred_currency=approved.preferred_currency,
        work_arrangement=approved.work_arrangement,
        max_days=approved.max_days,
    )
    plan = SearchPlan(
        title_query=approved.titles[0],
        rationale=state["search_plan"].get("rationale"),
        **approved.model_dump(),
    )
    return {
        "search_plan": plan.model_dump(),
        "approved_search": plan.model_dump(),
        "llm_error": None,
        "search_error": None,
        "batch_extractions": None,
        "draft_brief": None,
        "expansion_count": 0,
        "broadening_notes": [],
        "seen_ids": [],
        "postings": [],
        "search_attempts": [],
        "title_matches": {},
        "exclusions": {},
    }


def load_sample_postings(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    sample_key = (plan.title_query.casefold(), plan.location.casefold())
    if sample_key == ("data analyst", "bengaluru"):
        sample_key = ("data analyst", "bangalore")
    postings = _sample_postings(datetime.now(UTC).date()).get(sample_key, [])
    return {
        "postings": [posting.model_dump() for posting in postings], "source": "sample",
        "title_matches": {p.source_id: best_title(p.title, plan.titles) or plan.title_query for p in postings},
    }


def search_adzuna(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    if plan.country is None:
        raise ValueError("An Adzuna search requires a country")
    attempts = list(state.get("search_attempts", []))
    notices = list(state["notices"])
    days = LOOKBACK_WINDOWS[state["expansion_count"]]
    titles = list(plan.titles)
    seen = set(state["seen_ids"])
    keys = set()
    for raw in state["postings"]:
        keys.update(identity_keys(JobPosting.model_validate(raw), plan.location))
    candidates = []
    exclusions = dict(state["exclusions"])
    remaining = plan.target_postings - len(state["postings"])
    exact_count = 0

    # Count only definite unique matches toward the page limit. Ambiguous rows
    # go to the next graph node, where a model can review them in batches.
    def qualify(job: JobPosting) -> bool:
        nonlocal exact_count
        identity = identity_keys(job, plan.location)
        if keys & identity:
            reason = "duplicate"
        elif conflicts(job, state["search_plan"]):
            reason = "scope conflict"
        else:
            match = best_title(job.title, plan.titles)
            if match or any(words(job.title) & words(name) for name in plan.titles) or job.description:
                keys.update(identity)
                candidates.append({"job": job.model_dump(), "match": match, "attempt": len(attempts)})
                if match:
                    exact_count += 1
                return bool(match)
            reason = "unrelated"
        exclusions[reason] = exclusions.get(reason, 0) + 1
        return False

    def on_page(info: dict[str, Any]) -> None:
        _emit_progress({
            "stage": "fetching_page",
            "title": info["title"],
            "days": info["lookback_days"],
            "page": info["page"],
            "max_pages": info["max_pages"],
            "api_total_count": info["api_total_count"],
            "matched_so_far": len(state["postings"]) + exact_count,
            "target": plan.target_postings,
            "sample_jobs": info["sample_jobs"],
            "message": f"Fetching “{info['title']}” ({info['lookback_days']}d) — page {info['page']}/{info['max_pages']}",
        })

    def on_retry(info: dict[str, Any]) -> None:
        _emit_progress({
            "stage": "retrying_adzuna",
            "days": days,
            "page": info["page"],
            "attempt": info["attempt"],
            "max_attempts": info["max_attempts"],
            "message": f"{info['reason']} on page {info['page']}; retrying ({info['attempt']}/{info['max_attempts']})…",
        })

    for index in range(len(titles)):
        tool = make_adzuna_tool(
            plan.country, plan.location, days, remaining - exact_count, seen, qualify,
            on_page=on_page, on_retry=on_retry,
        )
        source = "planned"
        if index == 0:
            _emit_progress({
                "stage": "selecting_title",
                "days": days,
                "titles": titles.copy(),
                "message": f"Choosing opening title for {days}-day search…",
            })
            selected = choose_search_title(tool, {
                "approved_titles": titles.copy(), "location": plan.location, "country": plan.country,
                "days": days, "previous_yields": attempts.copy(), "remaining": remaining,
            })
            if selected not in titles:
                return {
                    "llm_error": _llm_failed("search tool selection"),
                    "search_attempts": attempts,
                    "candidates": candidates,
                    "seen_ids": sorted(seen),
                    "notices": notices,
                    "exclusions": exclusions,
                }
            titles.remove(selected)
            titles.insert(0, selected)
            source = "model"
        title = titles[index]
        call = {
            "stage": "tool_call", "call_id": len(attempts) + 1, "title": title,
            "location": plan.location, "days": days, "query_source": source,
        }
        _emit_progress({
            **call, "status": "started", "message": f"Searching Adzuna for “{title}” ({days}d)…",
        })
        fetched = 0
        try:
            results = tool.invoke({"title": title})
            fetched = len(results.postings)
            seen.update(results.postings)
            error = results.error
            total = results.api_total_count
        except AdzunaError as exc:
            error = exc
            total = None
        _emit_progress({
            **call, "status": "failed" if error else "done",
            "fetched": fetched, "api_total_count": total, "error": str(error) if error else None,
            "message": f"Adzuna search failed for “{title}”" if error else f"Finished searching for “{title}”",
        })
        attempts.append(SearchAttempt(
            title_query=title, lookback_days=days, query_source=source,
            new_relevant_postings=0, api_total_count=total, error=str(error) if error else None,
        ).model_dump())
        if error or exact_count >= remaining:
            break
    return {
        "search_attempts": attempts, "candidates": candidates, "seen_ids": sorted(seen),
        "notices": notices, "exclusions": exclusions,
        "search_error": (error.status_code, str(error)) if error else None,
    }


def evaluate_relevance(state: RunState) -> dict:
    if state.get("llm_error"):
        return {}
    plan = state["search_plan"]
    postings = list(state["postings"])
    attempts = [dict(item) for item in state["search_attempts"]]
    matches = dict(state["title_matches"])
    excluded = dict(state["exclusions"])
    ambiguous = [JobPosting.model_validate(item["job"]) for item in state["candidates"] if not item["match"]]
    _emit_progress({
        "stage": "evaluating_relevance",
        "candidates": len(state["candidates"]),
        "ambiguous": len(ambiguous),
        "exact": len(state["candidates"]) - len(ambiguous),
        "message": f"Reviewing {len(state['candidates'])} candidate(s) ({len(ambiguous)} ambiguous)…",
    })
    # Keep model work bounded even if the API returns hundreds of noisy results.
    if len(ambiguous) > MAX_AMBIGUOUS_PER_WINDOW:
        scope = set().union(*(words(title) for title in plan["titles"]))
        ambiguous.sort(key=lambda job: (-len(words(job.title) & scope), job.source_id))
        reason = "outside semantic review limit"
        excluded[reason] = excluded.get(reason, 0) + len(ambiguous) - MAX_AMBIGUOUS_PER_WINDOW
        ambiguous = ambiguous[:MAX_AMBIGUOUS_PER_WINDOW]
    decisions, unavailable = classify_ambiguous(ambiguous, plan)
    if unavailable:
        return {"llm_error": _llm_failed("posting relevance evaluation"), "candidates": []}
    rejected = len(ambiguous) - len(decisions)
    if rejected:
        excluded["unrelated"] = excluded.get("unrelated", 0) + rejected
    for item in state["candidates"]:
        job = item["job"]
        match = item["match"] or decisions.get(job["source_id"])
        if match:
            matches[job["source_id"]] = match
            postings.append(job)
            attempts[item["attempt"]]["new_relevant_postings"] += 1
            if len(postings) >= plan["target_postings"]:
                break
    return {
        "postings": postings, "title_matches": matches, "candidates": [], "exclusions": excluded,
        "search_attempts": attempts, "search_error": None if postings else state.get("search_error"),
    }


def broaden_search(state: RunState) -> dict:
    current_index = state["expansion_count"]
    next_index = current_index + 1
    plan = SearchPlan.model_validate(state["search_plan"])
    next_days = LOOKBACK_WINDOWS[next_index]
    notes = list(state.get("broadening_notes", []))
    updated_titles = list(plan.titles)
    new_titles: list[str] = []

    if state.get("source") == "adzuna":
        decision = plan_broadening({
            "titles": updated_titles,
            "location": plan.location,
            "country": plan.country,
            "seniority": plan.seniority,
            "next_lookback_days": next_days,
            "posting_count": len(state.get("postings", [])),
            "target_postings": plan.target_postings,
            "previous_yields": state.get("search_attempts", []),
        })
        if decision is None:
            return {"llm_error": _llm_failed("search broadening")}
        existing = {title.casefold() for title in updated_titles}
        for candidate in decision.added_titles:
            if len(updated_titles) >= 5:
                break
            if candidate and any(ch.isalnum() for ch in candidate) and candidate.casefold() not in existing:
                updated_titles.append(candidate)
                new_titles.append(candidate)
                existing.add(candidate.casefold())
        if new_titles:
            notes.append(
                f"Retry {next_index} (widened to {next_days}d): Added {', '.join(new_titles)}"
            )
        else:
            notes.append(f"Retry {next_index} (widened to {next_days}d): Kept existing titles")

    added_note = f" (added {', '.join(new_titles)})" if new_titles else ""
    _emit_progress({
        "stage": "broadening",
        "from_days": LOOKBACK_WINDOWS[current_index],
        "to_days": next_days,
        "postings_so_far": len(state.get("postings", [])),
        "target": plan.target_postings,
        "added_titles": new_titles,
        "message": (
            f"Widening search window from {LOOKBACK_WINDOWS[current_index]}d "
            f"to {next_days}d{added_note}…"
        ),
    })
    updated_plan = plan.model_copy(update={"titles": updated_titles}).model_dump()
    return {
        "expansion_count": next_index,
        "search_plan": updated_plan,
        "broadening_notes": notes,
    }


def route_search(state: RunState) -> list[Send] | str:
    if state.get("llm_error"):
        return "review_plan" if state["source"] == "adzuna" else END
    plan = state["search_plan"]
    index = state["expansion_count"]
    if (
        not state["search_attempts"][-1]["error"]
        and len(state["postings"]) < plan["target_postings"]
        and index + 1 < len(LOOKBACK_WINDOWS)
        and LOOKBACK_WINDOWS[index + 1] <= plan["max_days"]
    ):
        return "broaden_search"
    return dispatch_batches(state)


def dispatch_batches(state: RunState) -> list[Send] | Literal["aggregate_metrics", "review_plan"]:
    if state.get("llm_error") or state.get("search_error"):
        return "review_plan" if state["source"] == "adzuna" else "aggregate_metrics"
    if not state["postings"]:
        return "aggregate_metrics"
    batches = list(analysis_batches(state["postings"], 40))
    total_batches = len(batches)
    return [
        Send("analyze_batch", {
            "postings": list(batch),
            "source": state["source"],
            "batch_index": index + 1,
            "total_batches": total_batches,
        })
        for index, batch in enumerate(batches)
    ]


def analyze_batch(state: dict) -> dict:
    postings = [JobPosting.model_validate(item) for item in state["postings"]]
    batch_index = int(state.get("batch_index", 1))
    total_batches = int(state.get("total_batches", 1))

    _emit_progress({
        "stage": "analyzing_batch",
        "status": "started",
        "batch_index": batch_index,
        "total_batches": total_batches,
        "batch_size": len(postings),
        "message": f"Extracting skills — batch {batch_index} of {total_batches}…",
    })

    evidence = {}
    extracted, reason = extract_batch_skills(state["postings"], evidence=evidence)
    if extracted is None:
        _emit_progress({
            "stage": "analyzing_batch",
            "status": "failed",
            "batch_index": batch_index,
            "total_batches": total_batches,
            "batch_size": len(postings),
            "message": f"Skill batch {batch_index} of {total_batches} failed",
        })
        return {"batch_extractions": [{
            "batch_index": batch_index,
            "posting_skills": {},
            "skill_evidence": {},
            "llm_failed": True,
            "failure_reason": reason,
        }]}
    _emit_progress({
        "stage": "analyzing_batch",
        "status": "done",
        "batch_index": batch_index,
        "total_batches": total_batches,
        "batch_size": len(postings),
        "used_fallback": False,
        "message": f"Completed skill batch {batch_index} of {total_batches}",
    })
    return {"batch_extractions": [{
        "batch_index": batch_index,
        "posting_skills": extracted,
        "skill_evidence": evidence,
        "llm_failed": False,
        "failure_reason": None,
    }]}


def aggregate_metrics(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    source = state["source"]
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

    _emit_progress({
        "stage": "aggregating",
        "postings": len(deduped_postings),
        "message": f"Computing demand, compensation & confidence metrics across {len(deduped_postings)} postings…",
    })

    # Merge batch skill extractions keyed by posting ID.
    extractions = state.get("batch_extractions", [])
    failed_batches = [batch for batch in extractions if batch.get("llm_failed")]
    if failed_batches:
        reasons = [str(batch["failure_reason"]) for batch in failed_batches if batch.get("failure_reason")]
        return {"llm_error": _llm_failed("skill extraction", reasons[0] if reasons else None), "draft_brief": None}

    merged_raw_skills: dict[str, list[str]] = {}
    llm_batches = len(extractions)
    skill_evidence = {}
    for batch in extractions:
        skill_evidence.update(batch.get("skill_evidence", {}))
        for posting_id, skills in batch.get("posting_skills", {}).items():
            merged_raw_skills.setdefault(posting_id, []).extend(skills)

    skill_method: SkillExtractionMethod = "llm" if deduped_postings else "none"

    analysis_window_days = max(
        (int(attempt["lookback_days"]) for attempt in attempts),
        default=plan.lookback_days if source == "sample" else plan.max_days,
    )
    api_counts = [
        int(attempt["api_total_count"])
        for attempt in attempts
        if attempt.get("api_total_count") is not None
    ]
    api_reported_count = max(api_counts) if api_counts else None
    default_currency = COUNTRY_CURRENCY.get(plan.country) if plan.country else None

    generated = datetime.now(UTC)
    salary_records: dict[str, SalaryCalculation] = {}
    demand = compute_demand_metrics(
        deduped_postings,
        today=generated.date(),
        source=source,
        target_postings=plan.target_postings,
        analysis_window_days=analysis_window_days,
        api_reported_count=api_reported_count,
        work_arrangement=plan.work_arrangement,
    )
    compensation = compute_compensation_metrics(
        deduped_postings,
        evidence=salary_records,
        default_currency=default_currency,
        preferred_currency=plan.preferred_currency,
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
    matches = state.get("title_matches", {})
    recommendations = build_recommendations(
        plan.titles, attempts, top_skills, compensation, title_matches=matches,
    )
    outlook = build_hiring_outlook(demand, top_skills)

    # Assemble traceable run notes.
    clarifications = [
        ClarificationRecord.model_validate(item)
        for item in state.get("clarification_log", [])
    ]
    country_suffix = f" ({plan.country.upper()})" if plan.country else ""
    scope_parts = [
        f"Titles: {', '.join(plan.titles)}",
        f"Location: {plan.location}{country_suffix}",
        f"Window: up to {plan.max_days} days",
        f"Target: {plan.target_postings} unique postings",
    ]
    if plan.seniority:
        scope_parts.append(f"Seniority: {plan.seniority}")
    if plan.work_arrangement:
        scope_parts.append(f"Work arrangement: {plan.work_arrangement}")
    if plan.preferred_currency:
        scope_parts.append(f"Preferred currency: {plan.preferred_currency}")
    search_scope = "; ".join(scope_parts) + "."
    search_expansions: list[str] = []
    previous_days: int | None = None
    for attempt in attempts:
        days = int(attempt["lookback_days"])
        prefix = f"Widened to {days}-day window" if previous_days and days > previous_days else f"{days}-day window"
        previous_days = days
        api_note = (
            f" (API unfiltered total: {int(attempt['api_total_count']):,})"
            if attempt.get("api_total_count") is not None
            else ""
        )
        line = (
            f"{prefix} ({attempt['title_query']}, {attempt['query_source']}): "
            f"{attempt['new_relevant_postings']} new relevant posting(s){api_note}"
        )
        if attempt.get("error"):
            line += f" [error: {attempt['error']}]"
        search_expansions.append(line)


    data_gaps = [f"Excluded {count} candidate(s): {reason}." for reason, count in state.get("exclusions", {}).items()]
    if demand.posting_count == 0:
        data_gaps.append("No relevant postings. The required outlook label has no supporting market evidence.")
    elif demand.posting_count < 20:
        data_gaps.append("Fewer than 20 relevant postings. The outlook has limited supporting evidence.")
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

    assumptions: list[str] = [
        "Approved titles are matched by normalized words and specificity. Ambiguous listings require a model match with quoted evidence.",
        "Postings are deduplicated by source ID, canonical URL and detailed content; each normalized skill is counted at most once per posting.",
        "Hiring outlook is directional because job postings measure employer demand rather than direct candidate supply.",
        *compensation.conversion_assumptions,
        *state.get("applied_preferences", []),
    ]
    if source == "adzuna":
        assumptions.append(f"Skill analysis: {llm_batches} LLM batch(es).")
        assumptions.append(f"Semantic review covers up to {MAX_AMBIGUOUS_PER_WINDOW} ambiguous candidates per window.")
        assumptions.extend(note for note in notices if "Nebius" in note)
    if api_reported_count is not None:
        assumptions.append(
            f"Adzuna's broader query count (up to {api_reported_count:,}) reflects unfiltered API matches; "
            f"all brief metrics are computed strictly from the {demand.posting_count:,} deduplicated relevant postings."
        )
    if plan.work_arrangement:
        assumptions.append(
            f"Adzuna has no native {plan.work_arrangement} filter; postings mentioning '{plan.work_arrangement}' "
            "are counted separately rather than excluding listings that omit work-arrangement metadata."
        )
    if source == "sample":
        assumptions = list(compensation.conversion_assumptions)
        assumptions.append("Sample postings are fictional fixture records analyzed by the LLM without live Adzuna calls.")

    proposed = PlanSnapshot.model_validate(state["proposed_search"]) if state.get("proposed_search") else None
    approved = PlanSnapshot.model_validate(state["approved_search"]) if state.get("approved_search") else None
    changes = []
    if proposed and approved:
        def describe(value: Any) -> str:
            return ", ".join(value) if isinstance(value, list) else str(value or "unspecified")

        for field, before in proposed.model_dump().items():
            after = getattr(approved, field)
            if before != after:
                changes.append(f"{field.replace('_', ' ').capitalize()}: {describe(before)} → {describe(after)}")
    run_notes = RunNotes(
        proposed_plan=proposed,
        approved_plan=approved,
        approval_changes=changes,
        automatic_expansions=state.get("broadening_notes", []),
        clarifications=clarifications,
        search_scope=search_scope,
        search_expansions=search_expansions + state.get("broadening_notes", []),
        postings_analyzed=demand.posting_count,
        skill_extraction_method=skill_method,
        data_gaps=data_gaps,
        assumptions=assumptions,
    )

    evidence_postings = [
        PostingEvidence(
            source_id=posting.source_id,
            original_currency=posting.original_currency,
            original_period=posting.original_period,
            salary_calculation=salary_records[posting.source_id],
            age_days=(max(0, (generated.date() - stamp).days)
                      if (stamp := parse_posting_date(posting.posted_at)) else None),
            matched_title=matches.get(posting.source_id),
            skill_evidence=skill_evidence.get(posting.source_id, []),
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
    brief = MarketBrief(
        generated_at=generated.isoformat(),
        country=plan.country,
        role=role,
        location=location,
        seniority=plan.seniority,
        work_arrangement=plan.work_arrangement,
        preferred_currency=plan.preferred_currency,
        source=source,
        posting_count=demand.posting_count,
        posting_shortfall=demand.posting_shortfall,
        skills=skills_dict,
        summary="",
        summary_source="llm",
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
    return {"draft_brief": brief.model_dump(), "notices": notices, "llm_error": None}


def build_brief(state: RunState) -> dict:
    brief = MarketBrief.model_validate(state["draft_brief"])
    plan = SearchPlan.model_validate(state["search_plan"])
    notices = list(state["notices"])
    attempts = state.get("search_attempts", [])
    role, location = brief.role, brief.location
    demand, outlook = brief.demand, brief.hiring_outlook
    _emit_progress({
        "stage": "summarizing",
        "role": role,
        "location": location,
        "message": f"Writing market brief summary for {role} in {location}…",
    })
    synthesis = summarize_brief({
        "source": brief.source, "role": role, "location": location,
        "demand": demand.model_dump(),
        "compensation": brief.compensation.model_dump(),
        "top_skills": [item.model_dump() for item in brief.top_skills[:5]],
        "recommendations": brief.recommendations.model_dump(),
        "allowed_outlooks": permitted_outlooks(demand, partial=any(item.get("error") for item in attempts)),
        "use_recent_activity": can_use_recency(demand),
        "data_gaps": brief.run_notes.data_gaps,
    })
    if synthesis is None:
        return {"llm_error": _llm_failed("market brief synthesis"), "draft_brief": None}

    brief.summary = synthesis.summary
    brief.summary_source = "llm"
    finding_by_title = {
        "Hiring volume and recency": synthesis.demand_finding,
        "Salary disclosure rate": synthesis.disclosure_finding,
        "Annual compensation benchmark": synthesis.compensation_finding,
        "Top requested skills": synthesis.skills_finding,
    }
    for insight in brief.insights:
        if insight.title in finding_by_title:
            insight.finding = finding_by_title[insight.title]
    brief.recommendations.title_rationale = synthesis.title_rationale
    brief.recommendations.skills_rationale = synthesis.skills_rationale
    brief.recommendations.salary_band.reason = synthesis.salary_band_reason
    outlook = HiringOutlook(
        label=synthesis.hiring_outlook_label,
        reason=synthesis.hiring_outlook_reason,
    )
    brief.hiring_outlook = outlook
    brief.run_notes.assumptions.append(
        "The model composed the brief from verified market facts. Salary quartiles use inclusive interpolation."
    )
    markdown = render_markdown(brief)
    artifacts = list(state.get("artifacts", []))
    version = len(artifacts) + 1
    artifact_id = f"brief-{version}"
    artifact = BriefArtifact(
        id=artifact_id,
        original_request=state["request"].copy(),
        approved_plan=SearchPlan.model_validate(state["approved_search"]) if state.get("approved_search") else plan,
        version=version,
        title=f"{role} — {location}",
        created_at=brief.generated_at or datetime.now(UTC).isoformat(),
        search_attempts=[SearchAttempt.model_validate(item) for item in attempts],
        brief=brief,
        brief_markdown=markdown,
    )
    artifacts.append(artifact.model_dump())

    history = list(state.get("history", []))
    posting_word = "posting" if demand.posting_count == 1 else "postings"
    history.append({
        "sender": "assistant",
        "text": (
            f"Market brief v{version} for {role} in {location} is ready "
            f"({demand.posting_count:,} unique {posting_word}; outlook: {outlook.label}). "
            "Inspect it in the artifact panel, ask a follow-up question, or refine the search."
        ),
        "artifact_id": artifact_id,
    })

    return {
        "phase": "completed",
        "draft_brief": None,
        "brief": brief.model_dump(),
        "artifacts": artifacts,
        "active_artifact_id": artifact_id,
        "history": history,
        "notices": notices,
        "llm_error": None,
    }


def _find_artifact(artifacts: list[dict[str, Any]], artifact_id: str | None) -> dict[str, Any] | None:
    if not artifacts:
        return None
    if artifact_id:
        for item in artifacts:
            if item.get("id") == artifact_id:
                return item
        return None
    return artifacts[-1]


def await_followup(state: RunState) -> dict:
    payload = interrupt({
        "status": "completed",
        "active_artifact_id": state.get("active_artifact_id"),
    })
    rollback = {
        "history": list(state.get("history", [])),
        "followup_requests": dict(state.get("followup_requests", {})),
    }
    message = str(payload["message"]).strip()
    requests = dict(rollback["followup_requests"])
    if payload.get("request_id"):
        requests[payload["request_id"]] = payload
    requested_artifact_id = payload.get("active_artifact_id") or state.get("active_artifact_id")
    artifacts = state.get("artifacts", [])
    resolved = _find_artifact(artifacts, requested_artifact_id)
    active_id = resolved["id"] if resolved else state.get("active_artifact_id")
    history = list(rollback["history"])
    history.append({"sender": "user", "text": message})
    return {
        "followup_requests": requests,
        "followup_rollback": rollback,
        "followup_message": message,
        "active_artifact_id": active_id,
        "history": history,
        "llm_error": None,
        "search_error": None,
    }


def handle_followup(state: RunState) -> dict:
    message = state["followup_message"]
    artifacts = list(state.get("artifacts", []))
    active_artifact = _find_artifact(artifacts, state.get("active_artifact_id"))
    live = state.get("source", "adzuna") == "adzuna"
    rollback = state.get("followup_rollback") or {
        "history": list(state.get("history", []))[:-1],
        "followup_requests": dict(state.get("followup_requests", {})),
    }

    if active_artifact is None:
        return {
            "followup_action": "refine_search",
            "chat": True,
            "message": message,
            "phase": "clarification",
            "questions": [],
            "clarification_log": [],
            "notices": [],
            "applied_preferences": [],
            "search_attempts": [],
            "broadening_notes": [],
            "llm_error": None,
            "search_error": None,
            "postings": [],
            "batch_extractions": None,
            "window_override": extract_window_override(message),
        }

    active_brief = MarketBrief.model_validate(active_artifact["brief"])
    decision = classify_followup(message, active_brief, artifacts, live=live)
    if decision is None:
        return {
            "followup_action": "qa",
            "phase": "completed",
            "history": rollback["history"],
            "followup_requests": rollback["followup_requests"],
            "followup_rollback": None,
            "llm_error": _llm_failed("follow-up routing"),
        }

    if decision.action == "clarify":
        history = [*state.get("history", []), {
            "sender": "assistant",
            "text": "Do you want to ask about this brief or run a new search? Include the change or question.",
        }]
        return {
            "phase": "completed",
            "history": history,
            "followup_action": "qa",
            "followup_rollback": None,
            "llm_error": None,
        }

    if decision.action == "qa":
        answer = answer_followup(message, active_artifact, artifacts, live=live)
        if answer is None:
            return {
                "followup_action": "qa",
                "phase": "completed",
                "history": rollback["history"],
                "followup_requests": rollback["followup_requests"],
                "followup_rollback": None,
                "llm_error": _llm_failed("follow-up answer"),
            }
        history = list(state.get("history", []))
        history.append({"sender": "assistant", "text": answer})
        return {
            "followup_action": "qa",
            "phase": "completed",
            "history": history,
            "notices": list(state.get("notices", [])),
            "followup_rollback": None,
            "llm_error": None,
        }

    prior_request = {}
    window = extract_window_override(message)
    if not decision.reset_request:
        # Each branch inherits its own approved edits, including a changed city or title.
        approved = active_artifact.get("approved_plan") or {}
        prior_request = {
            key: value for key, value in {
                "role": active_brief.role,
                "location": active_brief.location,
                "seniority": active_brief.seniority,
                "work_arrangement": active_brief.work_arrangement,
                "preferred_currency": active_brief.preferred_currency,
                "country": approved.get("country"),
                "variants": approved.get("titles", [])[1:],
                "whole_region": (active_artifact.get("original_request") or {}).get("whole_region", False),
            }.items() if value is not None
        }
        window = window or approved.get("max_days")

    return {
        "followup_action": "refine_search",
        "phase": "clarification",
        "chat": True,
        "message": message,
        "request": prior_request,
        "clarification_rounds": 0,
        "questions": [],
        "clarification_log": [],
        "notices": [],
        "applied_preferences": [],
        "search_attempts": [],
        "broadening_notes": [],
        "search_error": None,
        "postings": [],
        "batch_extractions": None,
        "window_override": window,
    }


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
    return "review_plan" if state["source"] == "adzuna" else "load_sample_postings"


builder = StateGraph(RunState)
builder.add_node("assess_scope", assess_scope)
builder.add_node("clarify", clarify)
builder.add_node("plan_search", plan_search)
builder.add_node("review_plan", review_plan)
builder.add_node("load_sample_postings", load_sample_postings)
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
    ["review_plan", "load_sample_postings", "clarify", "await_followup"],
)
builder.add_conditional_edges(
    "load_sample_postings", dispatch_batches, ["analyze_batch", "aggregate_metrics"]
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
    lambda state: ("review_plan" if state["source"] == "adzuna" else END) if state.get("llm_error") else "build_brief",
    ["build_brief", "review_plan", END],
)
builder.add_conditional_edges(
    "build_brief",
    lambda state: ("review_plan" if state["source"] == "adzuna" else END) if state.get("llm_error") else "await_followup",
    ["await_followup", "review_plan", END],
)
builder.add_edge("await_followup", "handle_followup")
builder.add_conditional_edges(
    "handle_followup",
    lambda state: "assess_scope" if state.get("followup_action") == "refine_search" else "await_followup",
    ["assess_scope", "await_followup"],
)
_active_store: BaseStore = InMemoryStore()
workflow = builder.compile(checkpointer=InMemorySaver(), store=_active_store)


def configure_persistence(checkpointer: BaseCheckpointSaver, store: BaseStore) -> None:
    global workflow, _active_store
    _active_store = store
    workflow = builder.compile(checkpointer=checkpointer, store=store)


def configure_checkpointer(checkpointer: BaseCheckpointSaver) -> None:
    configure_persistence(checkpointer, _active_store)


# Serialize competing resumes for one thread without blocking unrelated live searches.
resume_locks = [Lock() for _ in range(128)]

router = APIRouter(prefix="/api/runs")
preferences_router = APIRouter(prefix="/api/preferences")


@preferences_router.get("")
def get_preferences(x_user_id: str | None = Header(default=None, alias="X-User-Id")) -> UserPreferences:
    return _load_user_preferences(_active_store, _resolve_user_id(x_user_id))


@preferences_router.put("")
def put_preferences(
    prefs: UserPreferences,
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> UserPreferences:
    user_id = _resolve_user_id(x_user_id)
    _active_store.put(_prefs_namespace(user_id), PREFERENCES_KEY, prefs.model_dump(exclude_none=True))
    return prefs


@preferences_router.delete("")
def delete_preferences(x_user_id: str | None = Header(default=None, alias="X-User-Id")) -> UserPreferences:
    user_id = _resolve_user_id(x_user_id)
    _active_store.delete(_prefs_namespace(user_id), PREFERENCES_KEY)
    return UserPreferences()


def _resolve_artifacts(state: RunState) -> tuple[list[BriefArtifact], str | None]:
    raw_artifacts = state.get("artifacts", [])
    if raw_artifacts:
        artifacts = [BriefArtifact.model_validate(item) for item in raw_artifacts]
        active_id = state.get("active_artifact_id")
        if not active_id or not any(item.id == active_id for item in artifacts):
            active_id = artifacts[-1].id
        return artifacts, active_id
    if "brief" in state:
        legacy_brief = MarketBrief.model_validate(state["brief"])
        legacy_artifact = BriefArtifact(
            id="brief-1",
            version=1,
            title=f"{legacy_brief.role} — {legacy_brief.location}",
            created_at="",
            search_attempts=[SearchAttempt.model_validate(item) for item in state.get("search_attempts", [])],
            brief=legacy_brief,
            brief_markdown=render_markdown(legacy_brief),
        )
        return [legacy_artifact], legacy_artifact.id
    return [], None


def run_response(thread_id: str, state: RunState, *, raise_errors: bool = True) -> RunResponse:
    if raise_errors and state.get("llm_error"):
        status_code, message = state["llm_error"]
        raise HTTPException(status_code, message)
    if raise_errors and state.get("search_error"):
        status_code, message = state["search_error"]
        raise HTTPException(status_code, message)
    questions = state.get("questions", [])
    plan = state.get("search_plan")
    artifacts, active_artifact_id = _resolve_artifacts(state)
    phase = state.get("phase")
    if questions:
        status: Literal["needs_clarification", "needs_approval", "completed"] = "needs_clarification"
    elif phase == "completed" or (phase is None and bool(artifacts)):
        status = "completed"
    else:
        status = "needs_approval"

    active_artifact = next((item for item in artifacts if item.id == active_artifact_id), None)
    brief = active_artifact.brief if (status == "completed" and active_artifact is not None) else None
    brief_markdown = (
        active_artifact.brief_markdown if (status == "completed" and active_artifact is not None) else None
    )
    return RunResponse(
        thread_id=thread_id,
        status=status,
        source=state.get("source", "adzuna"),
        history=[ConversationTurn.model_validate(turn) for turn in state.get("history", [])],
        notices=state.get("notices", []),
        questions=[Question.model_validate(question) for question in questions],
        search_plan=SearchPlan.model_validate(plan) if plan is not None else None,
        search_attempts=[SearchAttempt.model_validate(item) for item in state.get("search_attempts", [])],
        brief=brief,
        brief_markdown=brief_markdown,
        artifacts=artifacts,
        active_artifact_id=active_artifact_id,
    )


def _resolve_llm_override(
    x_llm_api_key: str | None = Header(default=None, alias="X-LLM-Api-Key"),
    x_llm_model: str | None = Header(default=None, alias="X-LLM-Model"),
    x_llm_base_url: str | None = Header(default=None, alias="X-LLM-Base-Url"),
) -> ModelSettings | None:
    try:
        return build_model_override(x_llm_api_key, model=x_llm_model, base_url=x_llm_base_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def list_runs(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> list[ThreadSummary]:
    return _list_thread_summaries(_resolve_user_id(x_user_id))


@router.post("")
def start_run(
    request: ChatRequest | HiringRequest,
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    llm_override: ModelSettings | None = Depends(_resolve_llm_override),
) -> RunResponse:
    thread_id = str(uuid4())
    user_id = _resolve_user_id(x_user_id)
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    if isinstance(request, ChatRequest):
        seed = request.model_dump(include={"seniority", "work_arrangement", "preferred_currency"}, exclude_none=True)
        initial: RunState = {
            "user_id": user_id,
            "request": seed,
            "source": request.source,
            "message": request.message,
            "chat": True,
            "history": [{"sender": "user", "text": request.message}],
        }
    else:
        source = request.source or ("adzuna" if request.country else "sample")
        if request.role and request.location:
            user_text = f"{request.role} in {request.location}"
        elif request.role:
            user_text = request.role
        else:
            user_text = f"Jobs in {request.location}"
        extras = [
            item
            for item in [
                request.country.upper() if request.country else None,
                request.seniority,
                request.work_arrangement,
                request.preferred_currency,
            ]
            if item
        ]
        if extras:
            user_text += f" ({', '.join(extras)})"
        initial = {
            "user_id": user_id,
            "request": request.model_dump(exclude={"source"}, exclude_none=True),
            "source": source,
            "chat": False,
            "history": [{"sender": "user", "text": user_text}],
        }
    try:
        with use_model_override(llm_override):
            state = workflow.invoke(initial, config)
    except LLMFailedError as exc:
        raise HTTPException(502, str(exc)) from exc
    response = run_response(thread_id, state)
    _record_thread_summary(user_id, response)
    return response


def _verify_approval_location(plan: Approval, proposed: dict) -> Approval:
    # Intake already checked this pair. Validate changes before resuming the graph.
    if plan.location.casefold() == proposed["location"].casefold() and plan.country == proposed["country"]:
        return plan
    decision = validate_search_location(plan.location, plan.country)
    if decision is None:
        raise HTTPException(*_llm_failed("location validation"))
    if decision.status == "valid":
        return plan.model_copy(update={"location": decision.canonical_location})
    messages = {
        "not_found": "Check the spelling and enter a real city or region.",
        "country_mismatch": "This place does not appear to be in the selected country. Change the place or country.",
        "ambiguous": "Enter one place and add its state or region to clarify.",
        "uncertain": "The model could not verify this place. Try its full name with its state or region.",
    }
    detail = messages[decision.status]
    if decision.status == "ambiguous" and decision.suggestions:
        detail += " Possible matches include " + ", ".join(decision.suggestions) + "."
    raise HTTPException(422, f"Location needs review. {detail}")


def continue_run(
    thread_id: str,
    payload: Approval | ChatAnswer | ClarificationAnswers | FollowUpRequest,
    llm_override: ModelSettings | None = None,
) -> RunResponse:
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    with resume_locks[hash(thread_id) % len(resume_locks)]:
        snapshot = workflow.get_state(config)
        if not snapshot.values:
            raise HTTPException(404, "Run not found")
        if isinstance(payload, Approval):
            expected = "review_plan"
        elif isinstance(payload, FollowUpRequest):
            expected = "await_followup"
            previous = snapshot.values.get("followup_requests", {}).get(payload.request_id)
            if previous:
                if previous != payload.model_dump(exclude_none=True):
                    raise HTTPException(409, "Request ID already used for a different follow-up")
                return run_response(thread_id, snapshot.values)
            if payload.active_artifact_id is not None and not any(
                item["id"] == payload.active_artifact_id for item in snapshot.values.get("artifacts", [])
            ):
                raise HTTPException(404, "Brief artifact not found")
        else:
            expected = "clarify"
        if not snapshot.interrupts or expected not in snapshot.next:
            raise HTTPException(409, "Run is not waiting for this action")
        updates = payload.model_dump(exclude_none=True)
        if expected == "clarify":
            if snapshot.values["chat"]:
                pending = {"message"}
                if not updates or not updates.keys() <= pending:
                    raise HTTPException(422, "Provide answers for the pending clarification fields")
            elif not isinstance(payload, ChatAnswer):
                pending = {question["field"] for question in snapshot.values["questions"]}
                if not updates or not updates.keys() <= pending:
                    raise HTTPException(422, "Provide answers for the pending clarification fields")
        try:
            with use_model_override(llm_override):
                if isinstance(payload, Approval):
                    updates = _verify_approval_location(payload, snapshot.values["search_plan"]).model_dump(exclude_none=True)
                state = workflow.invoke(Command(resume=updates), config)
        except LLMFailedError as exc:
            raise HTTPException(502, str(exc)) from exc
    response = run_response(thread_id, state)
    _record_thread_summary(str(state.get("user_id", "default")), response)
    return response


@router.get("/{thread_id}")
def get_run(thread_id: str) -> RunResponse:
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = workflow.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "Run not found")
    return run_response(thread_id, snapshot.values, raise_errors=False)


@router.post("/{thread_id}/resume")
def resume_run(
    thread_id: str,
    answers: ChatAnswer | ClarificationAnswers,
    llm_override: ModelSettings | None = Depends(_resolve_llm_override),
) -> RunResponse:
    return continue_run(thread_id, answers, llm_override=llm_override)


@router.post("/{thread_id}/approve")
def approve_run(
    thread_id: str,
    plan: Approval,
    llm_override: ModelSettings | None = Depends(_resolve_llm_override),
) -> RunResponse:
    return continue_run(thread_id, plan, llm_override=llm_override)


@router.post("/{thread_id}/approve/stream")
def approve_run_stream(
    thread_id: str,
    plan: Approval,
    llm_override: ModelSettings | None = Depends(_resolve_llm_override),
) -> StreamingResponse:
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}
    snapshot = workflow.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "Run not found")
    if not snapshot.interrupts or "review_plan" not in snapshot.next:
        raise HTTPException(409, "Run is not waiting for this action")
    def _stream_approval():
        # Run workflow.stream on a single thread so resume_locks and ContextVar overrides
        # stay bound to the same OS thread across SSE yields in Starlette's threadpool.
        frames: Queue[str | None] = Queue()

        def _worker() -> None:
            try:
                with resume_locks[hash(thread_id) % len(resume_locks)], use_model_override(llm_override):
                    latest = workflow.get_state(config)
                    if not latest.values:
                        frames.put(_sse_frame("error", json.dumps({"status_code": 404, "detail": "Run not found"})))
                        return
                    if not latest.interrupts or "review_plan" not in latest.next:
                        frames.put(_sse_frame("error", json.dumps({"status_code": 409, "detail": "Run is not waiting for this action"})))
                        return
                    proposed = latest.values["search_plan"]
                    if plan.location.casefold() != proposed["location"].casefold() or plan.country != proposed["country"]:
                        frames.put(_sse_frame("progress", json.dumps({
                            "stage": "checking_location", "message": "Checking the edited location…",
                        })))
                    updates = _verify_approval_location(plan, proposed).model_dump(exclude_none=True)
                    for mode, chunk in workflow.stream(
                        Command(resume=updates),
                        config,
                        stream_mode=["custom", "values"],
                    ):
                        if mode == "custom" and isinstance(chunk, dict):
                            frames.put(_sse_frame("progress", json.dumps(chunk)))
                    final_state = workflow.get_state(config).values
                    if final_state.get("llm_error"):
                        status_code, detail = final_state["llm_error"]
                        frames.put(_sse_frame("error", json.dumps({"status_code": status_code, "detail": detail})))
                        return
                    if final_state.get("search_error"):
                        status_code, detail = final_state["search_error"]
                        frames.put(_sse_frame("error", json.dumps({"status_code": status_code, "detail": detail})))
                        return
                    response = run_response(thread_id, final_state)
                    _record_thread_summary(str(final_state.get("user_id", "default")), response)
                    frames.put(_sse_frame("done", response.model_dump_json()))
            except HTTPException as exc:
                frames.put(_sse_frame("error", json.dumps({"status_code": exc.status_code, "detail": exc.detail})))
            except LLMFailedError as exc:
                frames.put(_sse_frame("error", json.dumps({
                    "status_code": 502,
                    "detail": str(exc),
                })))
            except Exception as exc:
                logger.exception("Streaming approval failed for thread %s", thread_id)
                frames.put(_sse_frame("error", json.dumps({
                    "status_code": 500,
                    "detail": str(exc) or "Search failed unexpectedly.",
                })))
            finally:
                frames.put(None)

        Thread(target=_worker, daemon=True).start()
        while (frame := frames.get()) is not None:
            yield frame

    return StreamingResponse(
        _stream_approval(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{thread_id}/followup")
def followup_run(
    thread_id: str,
    followup: FollowUpRequest,
    llm_override: ModelSettings | None = Depends(_resolve_llm_override),
) -> RunResponse:
    return continue_run(thread_id, followup, llm_override=llm_override)


def _get_completed_brief(thread_id: str, artifact_id: str | None = None) -> MarketBrief:
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = workflow.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "Run not found")
    artifacts, active_id = _resolve_artifacts(snapshot.values)
    if not artifacts:
        raise HTTPException(409, "Run has not completed yet")
    target_id = artifact_id or active_id
    match = next((item for item in artifacts if item.id == target_id), None)
    if match is None:
        raise HTTPException(404, "Brief artifact not found")
    return match.brief


@router.get("/{thread_id}/export/json")
def export_brief_json(
    thread_id: str,
    artifact_id: str | None = Query(default=None),
) -> Response:
    brief = _get_completed_brief(thread_id, artifact_id=artifact_id)
    return Response(
        content=brief.model_dump_json(indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{brief_filename(brief, "json")}"'},
    )


@router.get("/{thread_id}/export/markdown")
def export_brief_markdown(
    thread_id: str,
    artifact_id: str | None = Query(default=None),
) -> Response:
    brief = _get_completed_brief(thread_id, artifact_id=artifact_id)
    return Response(
        content=render_markdown(brief),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{brief_filename(brief, "md")}"'},
    )

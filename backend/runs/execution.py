from collections.abc import Callable
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command, StateSnapshot

from backend.model.client import LLMFailedError
from backend.model.config import ModelSettings, use_model_override
from backend.model.search import validate_search_location
from backend.runs import graph as run_graph
from backend.runs.responses import run_response
from backend.runs.schemas import Approval, ChatAnswer, ChatRequest, ClarificationAnswers, FollowUpRequest, HiringRequest, RunResponse
from backend.runs.state import RunState
from backend.runs.support import ANALYSIS_CONCURRENCY, llm_failure
from backend.runs.thread_history import record_thread_summary


# Serialize competing resumes for one thread without blocking unrelated searches.
_resume_locks = [Lock() for _ in range(128)]


def execution_config(thread_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id}, "max_concurrency": ANALYSIS_CONCURRENCY}


def resume_lock(thread_id: str):
    return _resume_locks[hash(thread_id) % len(_resume_locks)]


def load_snapshot(config: RunnableConfig) -> StateSnapshot:
    snapshot = run_graph.workflow.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "Run not found")
    return snapshot


def _require_live_run(state: RunState) -> None:
    if state.get("source") == "sample":
        raise HTTPException(409, "This sample run cannot continue. Start a live Adzuna run.")


def require_waiting(snapshot: StateSnapshot, expected: str) -> None:
    if not snapshot.interrupts or expected not in snapshot.next:
        raise HTTPException(409, "Run is not waiting for this action")


def approval_snapshot(config: RunnableConfig) -> StateSnapshot:
    snapshot = load_snapshot(config)
    _require_live_run(snapshot.values)
    require_waiting(snapshot, "review_plan")
    return snapshot


def approval_updates(
    plan: Approval,
    proposed: dict,
    on_location_check: Callable[[], None] | None = None,
) -> dict:
    # Intake already checked this pair. Validate changes before resuming the graph.
    if plan.location.casefold() == proposed["location"].casefold() and plan.country == proposed["country"]:
        return plan.model_dump(exclude_none=True)
    if on_location_check is not None:
        on_location_check()
    decision = validate_search_location(plan.location, plan.country)
    if decision is None:
        raise HTTPException(*llm_failure("location validation"))
    if decision.status == "valid":
        return plan.model_copy(update={"location": decision.canonical_location}).model_dump(exclude_none=True)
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


def finish_run(thread_id: str, state: RunState) -> RunResponse:
    response = run_response(thread_id, state)
    record_thread_summary(str(state.get("user_id", "default")), response)
    return response


def start_research(
    request: ChatRequest | HiringRequest,
    user_id: str,
    llm_override: ModelSettings | None,
) -> RunResponse:
    thread_id = str(uuid4())
    config = execution_config(thread_id)
    if isinstance(request, ChatRequest):
        seed = request.model_dump(include={"seniority", "work_arrangement", "preferred_currency"}, exclude_none=True)
        initial: RunState = {
            "user_id": user_id,
            "request": seed,
            "source": "adzuna",
            "message": request.message,
            "chat": True,
            "history": [{"sender": "user", "text": request.message}],
        }
    else:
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
            "source": "adzuna",
            "chat": False,
            "history": [{"sender": "user", "text": user_text}],
        }
    try:
        with use_model_override(llm_override):
            state = run_graph.workflow.invoke(initial, config)
    except LLMFailedError as exc:
        raise HTTPException(502, str(exc)) from exc
    return finish_run(thread_id, state)


def continue_run(
    thread_id: str,
    payload: Approval | ChatAnswer | ClarificationAnswers | FollowUpRequest,
    llm_override: ModelSettings | None = None,
) -> RunResponse:
    config = execution_config(thread_id)
    with resume_lock(thread_id):
        snapshot = load_snapshot(config)
        _require_live_run(snapshot.values)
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
        require_waiting(snapshot, expected)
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
                    updates = approval_updates(payload, snapshot.values["search_plan"])
                state = run_graph.workflow.invoke(Command(resume=updates), config)
        except LLMFailedError as exc:
            raise HTTPException(502, str(exc)) from exc
    return finish_run(thread_id, state)

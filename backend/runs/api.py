from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import StreamingResponse

from backend.brief import MarketBrief
from backend.brief_markdown import brief_filename, render_markdown
from backend.model.config import ModelSettings, build_model_override
from backend.runs import graph as run_graph
from backend.runs.approval_stream import approval_frames
from backend.runs.execution import continue_run, load_snapshot, start_research
from backend.runs.preferences import PREFERENCES_KEY, load_user_preferences, preferences_namespace, resolve_user_id
from backend.runs.responses import resolve_artifacts, run_response
from backend.runs.schemas import (
    Approval, ChatAnswer, ChatRequest, ClarificationAnswers, FollowUpRequest,
    HiringRequest, RunResponse, ThreadSummary, UserPreferences,
)
from backend.runs.thread_history import list_thread_summaries


router = APIRouter(prefix="/api/runs")
preferences_router = APIRouter(prefix="/api/preferences")


@preferences_router.get("")
def get_preferences(x_user_id: str | None = Header(default=None, alias="X-User-Id")) -> UserPreferences:
    return load_user_preferences(run_graph.active_store, resolve_user_id(x_user_id))


@preferences_router.put("")
def put_preferences(
    prefs: UserPreferences,
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> UserPreferences:
    user_id = resolve_user_id(x_user_id)
    run_graph.active_store.put(preferences_namespace(user_id), PREFERENCES_KEY, prefs.model_dump(exclude_none=True))
    return prefs


@preferences_router.delete("")
def delete_preferences(x_user_id: str | None = Header(default=None, alias="X-User-Id")) -> UserPreferences:
    user_id = resolve_user_id(x_user_id)
    run_graph.active_store.delete(preferences_namespace(user_id), PREFERENCES_KEY)
    return UserPreferences()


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
    return list_thread_summaries(resolve_user_id(x_user_id))


@router.post("")
def start_run(
    request: ChatRequest | HiringRequest,
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    llm_override: ModelSettings | None = Depends(_resolve_llm_override),
) -> RunResponse:
    return start_research(request, resolve_user_id(x_user_id), llm_override)


@router.get("/{thread_id}")
def get_run(thread_id: str) -> RunResponse:
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = load_snapshot(config)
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
    return StreamingResponse(
        approval_frames(thread_id, plan, llm_override),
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
    snapshot = load_snapshot(config)
    artifacts, active_id = resolve_artifacts(snapshot.values)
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

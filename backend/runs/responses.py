from typing import Literal

from fastapi import HTTPException

from backend.brief import MarketBrief
from backend.brief_markdown import render_markdown
from backend.intake import Question
from backend.runs.schemas import BriefArtifact, ConversationTurn, RunResponse, SearchAttempt, SearchPlan
from backend.runs.state import RunState


def resolve_artifacts(state: RunState) -> tuple[list[BriefArtifact], str | None]:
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
    artifacts, active_artifact_id = resolve_artifacts(state)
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

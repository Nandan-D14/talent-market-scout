from typing import Annotated, Any, Literal, TypedDict

from backend.brief import PostingSource


def _merge_batch_extractions(existing: list[dict] | None, update: list[dict] | None) -> list[dict]:
    if update is None:
        return []
    return [*(existing or []), *update]


class SkillBatchInput(TypedDict, total=False):
    postings: list[dict]
    batch_index: int
    total_batches: int


class ReportDraftState(TypedDict, total=False):
    notices: list[str]
    applied_preferences: list[str]
    clarification_log: list[dict[str, str]]
    search_plan: dict
    proposed_search: dict | None
    approved_search: dict | None
    search_attempts: list[dict[str, str | int | None]]
    postings: list[dict]
    broadening_notes: list[str]
    title_matches: dict[str, str]
    exclusions: dict[str, int]
    source: PostingSource
    batch_extractions: Annotated[list[dict], _merge_batch_extractions]


class RunState(ReportDraftState, total=False):
    user_id: str
    phase: Literal["clarification", "approval", "completed"]
    window_override: Literal[30, 60, 90] | None
    request: dict
    message: str
    chat: bool
    history: list[dict[str, Any]]
    questions: list[dict[str, Any]]
    llm_error: tuple[int, str] | None
    search_error: tuple[int, str] | None
    candidates: list[dict]
    expansion_count: int
    seen_ids: list[str]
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

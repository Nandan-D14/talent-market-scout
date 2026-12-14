import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from backend.brief import MarketBrief
from backend.model.followup import classify_followup_llm


_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_WINDOW_RE = re.compile(r"\b(30|60|90)\s*[-]?\s*days?\b", re.IGNORECASE)


class FollowUpDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["qa", "refine_search", "clarify"]
    reset_request: bool = False


def extract_window_override(message: str) -> Literal[30, 60, 90] | None:
    match = _WINDOW_RE.search(message)
    if not match:
        return None
    value = int(match.group(1))
    if value == 30:
        return 30
    if value == 60:
        return 60
    if value == 90:
        return 90
    return None


def classify_followup(
    message: str,
    active_brief: MarketBrief,
    all_artifacts: list[dict[str, Any]] | None = None,
    *,
    live: bool = True,
) -> FollowUpDecision | None:
    del live
    artifacts = all_artifacts or []
    context = {
        "message": message,
        "active_brief": {
            "role": active_brief.role,
            "location": active_brief.location,
            "seniority": active_brief.seniority,
            "work_arrangement": active_brief.work_arrangement,
            "preferred_currency": active_brief.preferred_currency,
            "analysis_window_days": active_brief.analysis_window_days,
        },
        "existing_artifacts": [
            {
                "id": item.get("id"),
                "title": item.get("title"),
            }
            for item in artifacts
        ],
    }
    raw = classify_followup_llm(context)
    if not raw:
        return None
    try:
        cleaned = _CODE_FENCE.sub("", raw.strip()).strip()
        return FollowUpDecision.model_validate_json(cleaned)
    except ValueError:
        return None

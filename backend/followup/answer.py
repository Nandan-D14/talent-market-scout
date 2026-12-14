from typing import Any

from backend.model.followup import answer_followup_llm

from .evidence import build_followup_context


def answer_followup(
    message: str,
    active_artifact: dict[str, Any],
    all_artifacts: list[dict[str, Any]],
    *,
    live: bool = True,
) -> str | None:
    """Return strictly LLM-grounded answer text, or None if the LLM fails."""
    del live
    context = build_followup_context(message, active_artifact, all_artifacts)
    return answer_followup_llm(context)

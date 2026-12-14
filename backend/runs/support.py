from typing import Any

from langgraph.config import get_stream_writer

from backend.model.client import MAX_MODEL_ATTEMPTS
from backend.model.config import model_settings


ANALYSIS_CONCURRENCY = 2
LOOKBACK_WINDOWS = (30, 60, 90)


def emit_progress(event: dict[str, Any]) -> None:
    try:
        writer = get_stream_writer()
    except RuntimeError:
        return
    if writer is not None:
        writer(event)


def llm_failure(stage: str, detail: str | None = None) -> tuple[int, str]:
    if model_settings() is None:
        return (502, "LLM failed: No LLM API key is configured. Add your API key and retry.")
    if detail:
        return (502, f"LLM failed: {detail}. Please retry.")
    return (502, f"LLM failed: {stage} failed after {MAX_MODEL_ATTEMPTS} attempts. Please retry.")

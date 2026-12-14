"""LLM configuration, transport, and task-specific model calls."""

from backend.narrative import BRIEF_SYNTHESIS_INSTRUCTION, BriefSynthesis

from .client import (
    LLMFailedError,
    MAX_MODEL_ATTEMPTS,
    _strip_code_fences,
    complete,
    request_completion,
    with_retry,
)
from .config import (
    ModelSettings,
    NEBIUS_DEFAULT_BASE_URL,
    build_model_override,
    model_settings,
    server_llm_info,
    supports_reasoning_effort,
    use_model_override,
    validate_base_url,
)
from .followup import answer_followup_llm, classify_followup_llm
from .prompts import (
    BROADENING_INSTRUCTION,
    FOLLOWUP_ANSWER_INSTRUCTION,
    FOLLOWUP_CLASSIFY_INSTRUCTION,
    LOCATION_REVIEW_INSTRUCTION,
    SEARCH_PLAN_INSTRUCTION,
    SKILL_EXTRACTION_INSTRUCTION,
)
from .search import (
    BroadeningDecision,
    LocationDecision,
    SearchPlanDraft,
    plan_broadening,
    plan_search_llm,
    validate_search_location,
)
from .skill_extraction import analysis_batches, description_excerpt, extract_batch_skills
from .synthesis import summarize_brief

__all__ = [
    "BRIEF_SYNTHESIS_INSTRUCTION",
    "BROADENING_INSTRUCTION",
    "BriefSynthesis",
    "BroadeningDecision",
    "FOLLOWUP_ANSWER_INSTRUCTION",
    "FOLLOWUP_CLASSIFY_INSTRUCTION",
    "LLMFailedError",
    "LOCATION_REVIEW_INSTRUCTION",
    "LocationDecision",
    "MAX_MODEL_ATTEMPTS",
    "ModelSettings",
    "NEBIUS_DEFAULT_BASE_URL",
    "SEARCH_PLAN_INSTRUCTION",
    "SKILL_EXTRACTION_INSTRUCTION",
    "SearchPlanDraft",
    "_strip_code_fences",
    "analysis_batches",
    "answer_followup_llm",
    "build_model_override",
    "classify_followup_llm",
    "complete",
    "description_excerpt",
    "extract_batch_skills",
    "model_settings",
    "plan_broadening",
    "plan_search_llm",
    "request_completion",
    "server_llm_info",
    "summarize_brief",
    "supports_reasoning_effort",
    "use_model_override",
    "validate_base_url",
    "validate_search_location",
    "with_retry",
]

from backend.narrative import (
    BRIEF_SYNTHESIS_INSTRUCTION,
    BriefSynthesis,
    NarrativeDraft,
    sentence_options,
)

from . import client
from .config import ModelSettings


def summarize_brief(evidence: dict) -> BriefSynthesis | None:
    options = sentence_options(evidence)
    feedback: dict[str, str] = {}

    def summarize(settings: ModelSettings) -> BriefSynthesis:
        raw = client.complete(
            settings, BRIEF_SYNTHESIS_INSTRUCTION,
            {**evidence, "sentence_options": options, **feedback}, as_json=True,
        )
        try:
            draft = NarrativeDraft.model_validate_json(client._strip_code_fences(raw))
            return draft.render(options, evidence.get("allowed_outlooks", []))
        except ValueError as exc:
            feedback["validation_feedback"] = str(exc)[:500]
            raise

    return client.with_retry(summarize)

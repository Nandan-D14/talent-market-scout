import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from . import client
from .config import ModelSettings
from .prompts import FOLLOWUP_ANSWER_INSTRUCTION, FOLLOWUP_CLASSIFY_INSTRUCTION


class _FollowUpClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["qa", "refine_search", "clarify"]
    reset_request: bool = False


def classify_followup_llm(context: dict) -> str | None:
    feedback: dict[str, str] = {}

    def classify(settings: ModelSettings) -> str:
        raw = client.complete(settings, FOLLOWUP_CLASSIFY_INSTRUCTION, {**context, **feedback}, as_json=True)
        try:
            validated = _FollowUpClassification.model_validate_json(client._strip_code_fences(raw))
            return validated.model_dump_json()
        except ValueError as exc:
            feedback["validation_feedback"] = (
                f"Previous response failed validation: {str(exc).splitlines()[0][:180]}. "
                'Return ONLY JSON matching {"action": "qa"|"refine_search"|"clarify", "reset_request": false}.'
            )
            raise

    return client.with_retry(classify)


def _canon_number(text: str) -> str:
    """Canonical string form so 146800.0 == 146800 and 43.50 == 43.5."""
    try:
        value = float(text)
    except ValueError:
        return text
    return str(int(value)) if value.is_integer() else f"{value:.10g}"


def _allowed_followup_figures(facts: str) -> set[str]:
    """Numbers in the evidence plus faithful re-expressions of them.

    Covers: shares rendered as percentages (0.43 -> 43 / 43.0), rounded values,
    compact money (146800 -> 146.8 / 147 for "$146.8K"), and small list ordinals.
    The LLM still cannot invent a figure that isn't derived from real evidence.
    """
    raw = re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3}\b)", "", facts))
    allowed: set[str] = {str(i) for i in range(0, 11)}  # list numbering, "v1", "top 5"
    for token in raw:
        value = float(token)
        variants = {value, round(value), round(value, 1), round(value, 2)}
        if 0 < value <= 1:  # shares/rates -> percentages
            pct = value * 100
            variants |= {pct, round(pct), round(pct, 1), round(pct, 2)}
        if value >= 1000:  # compact money: 146800 -> 146.8K / 147K, 1.2M
            for div in (1_000, 1_000_000):
                scaled = value / div
                if scaled >= 1:
                    variants |= {round(scaled), round(scaled, 1), round(scaled, 2)}
        allowed |= {_canon_number(repr(float(v))) for v in variants}
    return allowed


def answer_followup_llm(context: dict) -> str | None:
    feedback: dict[str, str] = {}

    def answer(settings: ModelSettings) -> str:
        content = client.complete(settings, FOLLOWUP_ANSWER_INSTRUCTION, {**context, **feedback})
        # Keep user-supplied numbers out of the evidence set.
        facts = json.dumps({k: v for k, v in context.items() if k != "question"}, ensure_ascii=False)
        allowed = _allowed_followup_figures(facts)
        claimed = {_canon_number(n) for n in re.findall(r"\d+(?:\.\d+)?", content.replace(",", ""))}
        try:
            unsupported = sorted(claimed - allowed)
            if unsupported:
                raise ValueError(f"Follow-up contains unsupported figures: {', '.join(unsupported[:8])}")
            if len(content) > 2500:
                raise ValueError("Follow-up answer too long")
            return content
        except ValueError as exc:
            feedback["validation_feedback"] = (
                f"Previous response failed validation: {str(exc).splitlines()[0][:180]}. "
                "Use ONLY exact numbers present in the supplied artifact evidence and stay under 1,600 characters."
            )
            raise

    return client.with_retry(answer)

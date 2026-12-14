from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import client
from .config import ModelSettings
from .prompts import BROADENING_INSTRUCTION, LOCATION_REVIEW_INSTRUCTION, SEARCH_PLAN_INSTRUCTION


class SearchPlanDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    titles: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = Field(
        min_length=1, max_length=5
    )
    max_days: Literal[30, 60, 90] = 90
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=320)]


def plan_search_llm(context: dict) -> SearchPlanDraft | None:
    feedback: dict[str, str] = {}

    def plan(settings: ModelSettings) -> SearchPlanDraft:
        raw = client.complete(settings, SEARCH_PLAN_INSTRUCTION, {**context, **feedback}, as_json=True)
        try:
            draft = SearchPlanDraft.model_validate_json(client._strip_code_fences(raw))
            if len({title.casefold() for title in draft.titles}) != len(draft.titles):
                raise ValueError("Each planned title must be unique")
            if any(not any(ch.isalnum() for ch in title) for title in draft.titles):
                raise ValueError("Each planned title must contain letters or numbers")
            override = context.get("window_override")
            remembered = context.get("remembered_max_days")
            if override in (30, 60, 90) and draft.max_days != override:
                raise ValueError(f"max_days must equal explicit window_override ({override})")
            if override not in (30, 60, 90) and remembered in (30, 60, 90) and draft.max_days != remembered:
                raise ValueError(f"max_days must equal remembered_max_days ({remembered})")
            return draft
        except ValueError as exc:
            feedback["validation_feedback"] = (
                f"Previous response failed validation: {str(exc).splitlines()[0][:180]}. "
                'Return ONLY valid JSON matching {"titles": [...], "max_days": 30|60|90, "rationale": "..."}.'
            )
            raise

    return client.with_retry(plan)


class LocationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["valid", "not_found", "country_mismatch", "ambiguous", "uncertain"]
    canonical_location: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None
    suggestions: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=3,
    )


def validate_search_location(location: str, country: str) -> LocationDecision | None:
    def validate(settings: ModelSettings) -> LocationDecision:
        raw = client.complete(settings, LOCATION_REVIEW_INSTRUCTION, {"location": location, "country": country}, as_json=True)
        decision = LocationDecision.model_validate_json(client._strip_code_fences(raw))
        if (decision.status == "valid") != (decision.canonical_location is not None):
            raise ValueError("Only a valid location may have a canonical name")
        return decision

    return client.with_retry(validate)


class BroadeningDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    added_titles: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=2
    )
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


def plan_broadening(context: dict) -> BroadeningDecision | None:
    feedback: dict[str, str] = {}

    def decide(settings: ModelSettings) -> BroadeningDecision:
        raw = client.complete(settings, BROADENING_INSTRUCTION, {**context, **feedback}, as_json=True)
        try:
            return BroadeningDecision.model_validate_json(client._strip_code_fences(raw))
        except ValueError as exc:
            feedback["validation_feedback"] = (
                f"Previous response failed validation: {str(exc).splitlines()[0][:180]}. "
                "Return ONLY JSON with added_titles (0 to 2 strings) and a concise rationale."
            )
            raise

    return client.with_retry(decide)

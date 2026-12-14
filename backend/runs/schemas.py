from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from backend.adzuna import Country
from backend.brief import MarketBrief, PostingSource, WorkArrangement
from backend.intake import CurrencyCode, Message, normalize_work_arrangement, Question, Text


def _reject_sample_source(value: Any) -> Any:
    if value == "sample":
        raise ValueError("Sample mode has been removed. Start a live Adzuna run.")
    return value


LivePostingSource = Annotated[Literal["adzuna"], BeforeValidator(_reject_sample_source)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatRequest(InputModel):
    message: Message
    source: LivePostingSource = "adzuna"
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None

    @field_validator("seniority", mode="before")
    @classmethod
    def _coerce_seniority(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class ChatAnswer(InputModel):
    message: Message


class FollowUpRequest(InputModel):
    request_id: Text | None = None
    message: Message
    active_artifact_id: str | None = None


class HiringRequest(InputModel):
    role: Text | None = None
    location: Text | None = None
    country: Country | None = None
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None
    source: LivePostingSource | None = None

    @field_validator("role", "location", "seniority", mode="before")
    @classmethod
    def _coerce_blank_text(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _require_role_or_location(self) -> "HiringRequest":
        if not self.role and not self.location:
            raise ValueError("Provide a job role or location")
        return self

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class ClarificationAnswers(InputModel):
    role: Text | None = None
    location: Text | None = None
    country: Text | None = None


class Approval(InputModel):
    titles: list[Text] = Field(min_length=1, max_length=5)
    location: Text
    country: Country
    max_days: Literal[30, 60, 90]
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None

    @field_validator("seniority", mode="before")
    @classmethod
    def _coerce_seniority(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("titles")
    @classmethod
    def unique_titles(cls, titles: list[str]) -> list[str]:
        if len({title.casefold() for title in titles}) != len(titles):
            raise ValueError("Each job title must be different")
        if any(not any(char.isalnum() for char in title) for title in titles):
            raise ValueError("Enter a job title with letters or numbers")
        return titles

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class UserPreferences(InputModel):
    preferred_currency: CurrencyCode | None = None
    work_arrangement: WorkArrangement | None = None
    max_days: Literal[30, 60, 90] | None = None

    @field_validator("work_arrangement", mode="before")
    @classmethod
    def _coerce_arrangement(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_work_arrangement(value) or value

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _coerce_currency(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip().upper() if isinstance(value, str) else value


class SearchPlan(BaseModel):
    title_query: Text
    titles: list[Text]
    location: Text
    country: Country | None = None
    seniority: Text | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: CurrencyCode | None = None
    lookback_days: Literal[30] = 30
    max_days: Literal[30, 60, 90] = 90
    target_postings: Literal[200] = 200
    rationale: str | None = None


class SearchAttempt(BaseModel):
    title_query: str
    lookback_days: int
    query_source: Literal["model", "planned"]
    new_relevant_postings: int
    api_total_count: int | None = None
    error: str | None = None


class ConversationTurn(BaseModel):
    sender: Literal["user", "assistant"]
    text: str
    artifact_id: str | None = None


class BriefArtifact(BaseModel):
    original_request: dict | None = None
    approved_plan: SearchPlan | None = None
    id: str
    version: int
    title: str
    created_at: str
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief
    brief_markdown: str


class ThreadSummary(BaseModel):
    thread_id: str
    title: str
    status: Literal["needs_clarification", "needs_approval", "completed"]
    source: PostingSource = "adzuna"
    artifact_count: int = 0
    updated_at: str


class RunResponse(BaseModel):
    thread_id: str
    status: Literal["needs_clarification", "needs_approval", "completed"]
    source: PostingSource = "adzuna"
    history: list[ConversationTurn] = []
    notices: list[str] = []
    questions: list[Question] = []
    search_plan: SearchPlan | None = None
    search_attempts: list[SearchAttempt] = []
    brief: MarketBrief | None = None
    brief_markdown: str | None = None
    artifacts: list[BriefArtifact] = []
    active_artifact_id: str | None = None

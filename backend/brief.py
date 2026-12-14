"""Validated market brief schemas and deterministic Markdown rendering."""

from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import AfterValidator, BaseModel, Field

from backend.brief_format import format_amount as format_amount, format_percent as format_percent
from backend.brief_markdown import (
    MAX_MARKDOWN_SKILLS as MAX_MARKDOWN_SKILLS,
    brief_filename as brief_filename,
    render_markdown as render_markdown,
)
from backend.skills import SkillEvidence

PostingSource = Literal["sample", "adzuna"]
WorkArrangement = Literal["remote", "hybrid", "onsite"]
SalaryPeriod = Literal["annual", "monthly", "weekly", "daily", "hourly"]
ConfidenceLevel = Literal["High", "Medium", "Low"]
OutlookLabel = Literal["Favourable", "Competitive", "Hard to fill"]
SkillExtractionMethod = Literal["llm", "keyword_fallback", "mixed", "keyword_sample", "none"]


def public_posting_url(raw: str) -> str | None:
    """Adzuna includes the application's ID in the tracking source on redirect links."""
    try:
        url = urlsplit(raw.strip())
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
            return None
    except ValueError:
        return None
    query = [
        (key, value) for key, value in parse_qsl(url.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_")
        and key.casefold() not in {"app_id", "app_key", "api_key", "gclid", "fbclid"}
    ]
    return url._replace(query=urlencode(query)).geturl()


PostingUrl = Annotated[str, AfterValidator(public_posting_url)] | None


class JobPosting(BaseModel):
    source_id: str
    title: str = ""
    employer: str | None = None
    posted_at: str | None = None
    description: str = ""
    source_url: PostingUrl = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    original_period: str | None = None
    original_currency: str | None = None
    salary_period: SalaryPeriod | None = None
    salary_is_predicted: bool = False


class SalaryCalculation(BaseModel):
    currency: str | None = None
    period: SalaryPeriod | None = None
    period_source: Literal["explicit", "inferred", "assumed"] | None = None
    multiplier: float | None = None
    annual_amount: float | None = None
    comparable: bool = False
    included: bool = False
    exclusion_reason: str | None = None


class PostingEvidence(BaseModel):
    salary_calculation: SalaryCalculation | None = None
    age_days: int | None = None
    matched_title: str | None = None
    skill_evidence: list[SkillEvidence] = Field(default_factory=list)
    source_id: str
    title: str
    employer: str | None = None
    posted_at: str | None = None
    source_url: PostingUrl = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    original_period: str | None = None
    original_currency: str | None = None
    salary_period: SalaryPeriod | None = None
    salary_is_predicted: bool = False
    skills: list[str] = Field(default_factory=list)


class RecencyMetrics(BaseModel):
    dated_postings: int = 0
    undated_postings: int = 0
    last_7_days: int = 0
    last_30_days: int = 0
    older_than_30_days: int = 0
    earliest_date: str | None = None
    latest_date: str | None = None
    share_last_7_days: float | None = None
    share_last_30_days: float | None = None


class EmployerCount(BaseModel):
    name: str
    count: int
    share: float


class DemandMetrics(BaseModel):
    posting_count: int
    target_postings: int
    posting_shortfall: int
    api_reported_count: int | None = None
    work_arrangement_matches: int | None = None
    source: PostingSource
    analysis_window_days: int
    recency: RecencyMetrics
    top_employers: list[EmployerCount] = Field(default_factory=list)
    known_employer_count: int = 0
    unique_employer_count: int = 0


class CompensationMetrics(BaseModel):
    analyzed_postings: int
    disclosed_count: int = 0
    predicted_excluded_count: int = 0
    disclosure_rate: float = 0.0
    comparable_count: int = 0
    excluded_incomparable_count: int = 0
    currency: str | None = None
    pay_period: Literal["annual"] = "annual"
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    min_observed: float | None = None
    max_observed: float | None = None
    withheld_reason: str | None = None
    conversion_assumptions: list[str] = Field(default_factory=list)


class SkillCount(BaseModel):
    skill: str
    count: int
    share: float


class Insight(BaseModel):
    category: Literal["demand", "compensation", "skills"]
    title: str
    finding: str
    confidence: ConfidenceLevel
    supporting_postings: int
    denominator_postings: int
    rationale: str


class SalaryBandRecommendation(BaseModel):
    available: bool
    currency: str | None = None
    pay_period: Literal["annual"] | None = None
    low: float | None = None
    median: float | None = None
    high: float | None = None
    supporting_postings: int = 0
    reason: str


class Recommendations(BaseModel):
    recommended_title: str
    title_rationale: str
    skills_to_highlight: list[str] = Field(default_factory=list)
    skills_rationale: str
    salary_band: SalaryBandRecommendation


class HiringOutlook(BaseModel):
    label: OutlookLabel
    reason: str


class ClarificationRecord(BaseModel):
    field: str
    question: str
    answer: str


class PlanSnapshot(BaseModel):
    titles: list[str]
    location: str
    country: str | None = None
    max_days: int
    seniority: str | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: str | None = None


class RunNotes(BaseModel):
    proposed_plan: PlanSnapshot | None = None
    approved_plan: PlanSnapshot | None = None
    approval_changes: list[str] = Field(default_factory=list)
    automatic_expansions: list[str] = Field(default_factory=list)
    clarifications: list[ClarificationRecord] = Field(default_factory=list)
    search_scope: str
    search_expansions: list[str] = Field(default_factory=list)
    postings_analyzed: int
    skill_extraction_method: SkillExtractionMethod
    data_gaps: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class MarketBrief(BaseModel):
    generated_at: str | None = None
    country: str | None = None
    role: str
    location: str
    seniority: str | None = None
    work_arrangement: WorkArrangement | None = None
    preferred_currency: str | None = None
    source: PostingSource = "sample"
    posting_count: int
    posting_shortfall: int
    skills: dict[str, int]
    summary: str
    summary_source: Literal["template", "llm"] = "template"
    analysis_window_days: int
    demand: DemandMetrics
    compensation: CompensationMetrics
    top_skills: list[SkillCount] = Field(default_factory=list)
    insights: list[Insight] = Field(default_factory=list)
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    run_notes: RunNotes
    evidence_postings: list[PostingEvidence] = Field(default_factory=list)

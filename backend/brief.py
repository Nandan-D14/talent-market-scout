"""Validated market brief schemas and deterministic Markdown rendering."""

import re
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import AfterValidator, BaseModel, Field

from backend.skills import SkillEvidence

PostingSource = Literal["sample", "adzuna"]
WorkArrangement = Literal["remote", "hybrid", "onsite"]
SalaryPeriod = Literal["annual", "monthly", "weekly", "daily", "hourly"]
ConfidenceLevel = Literal["High", "Medium", "Low"]
OutlookLabel = Literal["Favourable", "Competitive", "Hard to fill"]
SkillExtractionMethod = Literal["llm", "keyword_fallback", "mixed", "keyword_sample", "none"]
MAX_MARKDOWN_SKILLS = 20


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


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def format_amount(amount: float, currency: str | None) -> str:
    prefix = f"{currency} " if currency else ""
    return prefix + f"{amount:,.2f}".rstrip("0").rstrip(".")


def format_percent(share: float) -> str:
    return f"{share * 100:.1f}%"


def brief_filename(brief: MarketBrief, extension: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{brief.role}-{brief.location}".casefold()).strip("-")
    base = slug[:80] if slug else "market-brief"
    return f"talent-market-brief-{base}.{extension.lstrip('.')}"


def render_markdown(brief: MarketBrief) -> str:
    source_label = "Adzuna (live postings)" if brief.source == "adzuna" else "Sample postings (fictional)"
    lines: list[str] = [
        f"# Talent Market Brief: {brief.role} — {brief.location}",
        "",
        f"- **Source:** {source_label}",
        f"- **Analysis Window:** Last {brief.analysis_window_days} days",
        f"- **Unique Postings Analyzed:** {brief.posting_count:,} (target: {brief.demand.target_postings:,})",
    ]
    if brief.generated_at:
        lines.append(f"- **Generated:** {brief.generated_at[:10]} UTC")
    if brief.country:
        lines.append(f"- **Country:** {brief.country.upper()}")
    if brief.posting_count < 20 and brief.generated_at:
        lines.append("- **Limited evidence.** " + ("Hiring difficulty cannot be established from zero postings."
                                               if not brief.posting_count else "Treat the outlook as directional."))
    if brief.demand.api_reported_count is not None:
        lines.append(
            f"- **Adzuna Broader Query Total (unfiltered):** {brief.demand.api_reported_count:,} "
            "(distinct from the deduplicated relevant sample analyzed)"
        )
    if brief.seniority:
        lines.append(f"- **Seniority Focus:** {brief.seniority}")
    if brief.work_arrangement:
        match_note = (
            f" ({brief.demand.work_arrangement_matches:,}/{brief.posting_count:,} postings mention it)"
            if brief.demand.work_arrangement_matches is not None and brief.posting_count > 0
            else ""
        )
        lines.append(f"- **Work Arrangement Preference:** {brief.work_arrangement}{match_note}")
    if brief.preferred_currency:
        lines.append(f"- **Preferred Currency:** {brief.preferred_currency}")
    lines.extend([
        f"- **Hiring Outlook:** **{brief.hiring_outlook.label}** — {brief.hiring_outlook.reason}",
        "",
        "## Executive Summary",
        "",
        brief.summary,
        "",
        "## Key Insights",
        "",
    ])

    for insight in brief.insights:
        lines.append(
            f"- **[{insight.confidence} confidence | {insight.supporting_postings}/{insight.denominator_postings} postings] "
            f"{insight.title}:** {insight.finding} _({insight.rationale})_"
        )

    lines.extend([
        "",
        "## Market Demand",
        "",
        f"- **Unique relevant postings analyzed:** {brief.demand.posting_count:,}",
    ])
    if brief.demand.api_reported_count is not None:
        lines.append(
            f"- **Broader API count reported (unfiltered max across queries):** {brief.demand.api_reported_count:,}"
        )
    if brief.demand.posting_shortfall > 0:
        lines.append(f"- **Target shortfall:** {brief.demand.posting_shortfall:,} postings below target")
    if brief.work_arrangement and brief.demand.work_arrangement_matches is not None:
        lines.append(
            f"- **Postings mentioning {brief.work_arrangement}:** "
            f"{brief.demand.work_arrangement_matches:,} of {brief.demand.posting_count:,}"
        )

    recency = brief.demand.recency
    if recency.dated_postings > 0:
        span = f"{recency.earliest_date} to {recency.latest_date}" if recency.earliest_date and recency.latest_date else "N/A"
        lines.append(
            f"- **Posting recency ({recency.dated_postings:,} dated):** "
            f"{recency.last_7_days:,} in last 7 days, {recency.last_30_days:,} in last 30 days, "
            f"{recency.older_than_30_days:,} older than 30 days (date span: {span})"
        )
    else:
        lines.append("- **Posting recency:** Posting dates were unavailable in the retrieved listings.")

    if brief.demand.top_employers:
        lines.extend([
            "",
            "### Top Hiring Employers",
            "",
            "| Employer | Postings | Share |",
            "| --- | ---: | ---: |",
        ])
        for employer in brief.demand.top_employers:
            lines.append(f"| {_cell(employer.name)} | {employer.count} | {format_percent(employer.share)} |")

    comp = brief.compensation
    lines.extend([
        "",
        "## Compensation",
        "",
        f"- **Salary disclosure rate:** {format_percent(comp.disclosure_rate)} "
        f"({comp.disclosed_count:,} of {comp.analyzed_postings:,} analyzed postings)",
        f"- **Comparable observations:** {comp.comparable_count:,}"
        + (f" ({comp.currency}, {comp.pay_period})" if comp.currency else ""),
    ])
    if comp.predicted_excluded_count > 0:
        lines.append(f"- **Predicted salaries excluded:** {comp.predicted_excluded_count:,}")
    if comp.excluded_incomparable_count > 0:
        lines.append(f"- **Incomparable disclosures excluded:** {comp.excluded_incomparable_count:,}")

    if comp.median is not None and comp.p25 is not None and comp.p75 is not None:
        lines.extend([
            f"- **Median annual pay:** {format_amount(comp.median, comp.currency)}",
            f"- **Middle 50% (25th–75th percentile):** "
            f"{format_amount(comp.p25, comp.currency)} – {format_amount(comp.p75, comp.currency)}",
        ])
        if comp.min_observed is not None and comp.max_observed is not None:
            lines.append(
                f"- **Observed range:** {format_amount(comp.min_observed, comp.currency)} – "
                f"{format_amount(comp.max_observed, comp.currency)}"
            )
    elif comp.withheld_reason:
        lines.append(f"- **Salary estimate:** Withheld — {comp.withheld_reason}")

    if comp.conversion_assumptions:
        lines.append("- **Conversion and comparability assumptions:**")
        for assumption in comp.conversion_assumptions:
            lines.append(f"  - {assumption}")

    lines.extend([
        "",
        "## Requested Skills",
        "",
    ])
    if brief.top_skills:
        lines.extend([
            "| Skill | Postings | Share |",
            "| --- | ---: | ---: |",
        ])
        for item in brief.top_skills[:MAX_MARKDOWN_SKILLS]:
            lines.append(f"| {_cell(item.skill)} | {item.count} | {format_percent(item.share)} |")
        if len(brief.top_skills) > MAX_MARKDOWN_SKILLS:
            lines.extend([
                "",
                f"_Showing top {MAX_MARKDOWN_SKILLS} of {len(brief.top_skills)} extracted skills; "
                "full list is available in the JSON export._",
            ])
    else:
        lines.append("No requested skills were identified in the analyzed postings.")

    rec = brief.recommendations
    lines.extend([
        "",
        "## Recommendations",
        "",
        f"- **Job title:** `{rec.recommended_title}` — {rec.title_rationale}",
    ])
    if rec.skills_to_highlight:
        lines.append(f"- **Skills to highlight:** {', '.join(rec.skills_to_highlight)} — {rec.skills_rationale}")
    else:
        lines.append(f"- **Skills to highlight:** None identified — {rec.skills_rationale}")

    band = rec.salary_band
    if band.available and band.low is not None and band.high is not None and band.median is not None:
        lines.append(
            f"- **Salary band ({band.pay_period}):** "
            f"{format_amount(band.low, band.currency)} – {format_amount(band.high, band.currency)} "
            f"(median {format_amount(band.median, band.currency)}, n={band.supporting_postings}) — {band.reason}"
        )
    else:
        lines.append(f"- **Salary band:** Unavailable — {band.reason}")

    notes = brief.run_notes
    lines.extend([
        "",
        "## Run Notes",
        "",
        f"- **Search scope:** {notes.search_scope}",
        f"- **Postings analyzed:** {notes.postings_analyzed:,}",
        f"- **Skill extraction method:** `{notes.skill_extraction_method}`",
    ])
    if notes.clarifications:
        lines.append("- **Clarifications:**")
        for item in notes.clarifications:
            lines.append(f"  - **{item.field}:** {item.question} → {item.answer}")
    if notes.proposed_plan:
        proposed = notes.proposed_plan
        lines.append(f"- **Proposed search:** {', '.join(proposed.titles)} in {proposed.location} "
                     f"({proposed.country or 'unspecified'}), up to {proposed.max_days} days.")
    if notes.approved_plan:
        lines.append("- **Approval:** " + (" / ".join(notes.approval_changes) or "Approved without edits."))
    if notes.automatic_expansions:
        lines.append("- **Automatic broadening:**")
        lines.extend(f"  - {item}" for item in notes.automatic_expansions)
    if notes.search_expansions:
        lines.append("- **Search attempts & expansions:**")
        for step in notes.search_expansions:
            if step not in notes.automatic_expansions:
                lines.append(f"  - {step}")
    if notes.data_gaps:
        lines.append("- **Data gaps:**")
        for gap in notes.data_gaps:
            lines.append(f"  - {gap}")
    if notes.assumptions:
        lines.append("- **Assumptions:**")
        for assumption in notes.assumptions:
            lines.append(f"  - {assumption}")

    return "\n".join(lines) + "\n"

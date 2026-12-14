from datetime import datetime
from typing import Any

from backend.adzuna import COUNTRY_CURRENCY
from backend.analysis.compensation import compute_compensation_metrics
from backend.analysis.demand import compute_demand_metrics, parse_posting_date
from backend.analysis.insights import build_insights
from backend.analysis.outlook import build_hiring_outlook
from backend.analysis.recommendations import build_recommendations
from backend.analysis.skill_counts import merge_skill_counts
from backend.brief import (
    ClarificationRecord, CompensationMetrics, DemandMetrics, JobPosting, MarketBrief,
    PlanSnapshot, PostingEvidence, RunNotes, SalaryCalculation, SkillExtractionMethod,
)
from backend.runs.schemas import SearchPlan
from backend.runs.search import MAX_AMBIGUOUS_PER_WINDOW
from backend.runs.state import ReportDraftState


def unique_postings(rows: list[dict]) -> list[JobPosting]:
    deduped_postings: list[JobPosting] = []
    seen_ids: set[str] = set()
    for raw in rows:
        posting = JobPosting.model_validate(raw)
        if posting.source_id not in seen_ids:
            seen_ids.add(posting.source_id)
            deduped_postings.append(posting)
    return deduped_postings


def _describe_search_attempts(attempts: list[dict[str, str | int | None]]) -> list[str]:
    search_expansions: list[str] = []
    previous_days: int | None = None
    for attempt in attempts:
        days = int(attempt["lookback_days"])
        prefix = f"Widened to {days}-day window" if previous_days and days > previous_days else f"{days}-day window"
        previous_days = days
        api_note = (
            f" (API unfiltered total: {int(attempt['api_total_count']):,})"
            if attempt.get("api_total_count") is not None
            else ""
        )
        line = (
            f"{prefix} ({attempt['title_query']}, {attempt['query_source']}): "
            f"{attempt['new_relevant_postings']} new relevant posting(s){api_note}"
        )
        if attempt.get("error"):
            line += f" [error: {attempt['error']}]"
        search_expansions.append(line)
    return search_expansions


def _build_run_notes(
    state: ReportDraftState,
    plan: SearchPlan,
    demand: DemandMetrics,
    compensation: CompensationMetrics,
    skill_method: SkillExtractionMethod,
    notices: list[str],
) -> RunNotes:
    attempts = state.get("search_attempts", [])
    clarifications = [
        ClarificationRecord.model_validate(item)
        for item in state.get("clarification_log", [])
    ]
    country_suffix = f" ({plan.country.upper()})" if plan.country else ""
    scope_parts = [
        f"Titles: {', '.join(plan.titles)}",
        f"Location: {plan.location}{country_suffix}",
        f"Window: up to {plan.max_days} days",
        f"Target: {plan.target_postings} unique postings",
    ]
    if plan.seniority:
        scope_parts.append(f"Seniority: {plan.seniority}")
    if plan.work_arrangement:
        scope_parts.append(f"Work arrangement: {plan.work_arrangement}")
    if plan.preferred_currency:
        scope_parts.append(f"Preferred currency: {plan.preferred_currency}")
    search_scope = "; ".join(scope_parts) + "."
    search_expansions = _describe_search_attempts(attempts)

    data_gaps = [f"Excluded {count} candidate(s): {reason}." for reason, count in state.get("exclusions", {}).items()]
    if demand.posting_count == 0:
        data_gaps.append("No relevant postings. The required outlook label has no supporting market evidence.")
    elif demand.posting_count < 20:
        data_gaps.append("Fewer than 20 relevant postings. The outlook has limited supporting evidence.")
    if demand.posting_shortfall > 0:
        data_gaps.append(
            f"Retrieved {demand.posting_count} unique posting(s), falling {demand.posting_shortfall} short of the {plan.target_postings} target."
        )
    if demand.recency.undated_postings > 0:
        data_gaps.append(f"{demand.recency.undated_postings} posting(s) were missing valid posting dates.")
    missing_employers = demand.posting_count - demand.known_employer_count
    if missing_employers > 0:
        data_gaps.append(f"{missing_employers} posting(s) were missing employer names.")
    if compensation.withheld_reason:
        data_gaps.append(f"Compensation benchmark withheld: {compensation.withheld_reason}")
    for attempt in attempts:
        if attempt.get("error"):
            data_gaps.append(
                f"Partial search error on '{attempt['title_query']}' ({attempt['lookback_days']}d): {attempt['error']}"
            )

    assumptions: list[str] = [
        "Approved titles are matched by normalized words and specificity. Ambiguous listings require a model match with quoted evidence.",
        "Postings are deduplicated by source ID, canonical URL and detailed content; each normalized skill is counted at most once per posting.",
        "Hiring outlook is directional because job postings measure employer demand rather than direct candidate supply.",
        *compensation.conversion_assumptions,
        *state.get("applied_preferences", []),
    ]
    assumptions.append(f"Skill analysis: {len(state.get('batch_extractions', []))} LLM batch(es).")
    assumptions.append(f"Semantic review covers up to {MAX_AMBIGUOUS_PER_WINDOW} ambiguous candidates per window.")
    assumptions.extend(note for note in notices if "Nebius" in note)
    if (api_reported_count := demand.api_reported_count) is not None:
        assumptions.append(
            f"Adzuna's broader query count (up to {api_reported_count:,}) reflects unfiltered API matches; "
            f"all brief metrics are computed strictly from the {demand.posting_count:,} deduplicated relevant postings."
        )
    if plan.work_arrangement:
        assumptions.append(
            f"Adzuna has no native {plan.work_arrangement} filter; postings mentioning '{plan.work_arrangement}' "
            "are counted separately rather than excluding listings that omit work-arrangement metadata."
        )

    proposed = PlanSnapshot.model_validate(state["proposed_search"]) if state.get("proposed_search") else None
    approved = PlanSnapshot.model_validate(state["approved_search"]) if state.get("approved_search") else None
    changes = []
    if proposed and approved:
        def describe(value: Any) -> str:
            return ", ".join(value) if isinstance(value, list) else str(value or "unspecified")

        for field, before in proposed.model_dump().items():
            after = getattr(approved, field)
            if before != after:
                changes.append(f"{field.replace('_', ' ').capitalize()}: {describe(before)} → {describe(after)}")
    return RunNotes(
        proposed_plan=proposed,
        approved_plan=approved,
        approval_changes=changes,
        automatic_expansions=state.get("broadening_notes", []),
        clarifications=clarifications,
        search_scope=search_scope,
        search_expansions=search_expansions + state.get("broadening_notes", []),
        postings_analyzed=demand.posting_count,
        skill_extraction_method=skill_method,
        data_gaps=data_gaps,
        assumptions=assumptions,
    )


def assemble_report_draft(
    state: ReportDraftState,
    plan: SearchPlan,
    deduped_postings: list[JobPosting],
    notices: list[str],
    generated: datetime,
) -> MarketBrief:
    source = state["source"]
    attempts = state.get("search_attempts", [])
    extractions = state.get("batch_extractions", [])
    merged_raw_skills: dict[str, list[str]] = {}
    skill_evidence = {}
    for batch in extractions:
        skill_evidence.update(batch.get("skill_evidence", {}))
        for posting_id, skills in batch.get("posting_skills", {}).items():
            merged_raw_skills.setdefault(posting_id, []).extend(skills)

    skill_method: SkillExtractionMethod = "llm" if deduped_postings else "none"

    analysis_window_days = max(
        (int(attempt["lookback_days"]) for attempt in attempts),
        default=plan.max_days,
    )
    api_counts = [
        int(attempt["api_total_count"])
        for attempt in attempts
        if attempt.get("api_total_count") is not None
    ]
    api_reported_count = max(api_counts) if api_counts else None
    default_currency = COUNTRY_CURRENCY.get(plan.country) if plan.country else None

    salary_records: dict[str, SalaryCalculation] = {}
    demand = compute_demand_metrics(
        deduped_postings,
        today=generated.date(),
        source=source,
        target_postings=plan.target_postings,
        analysis_window_days=analysis_window_days,
        api_reported_count=api_reported_count,
        work_arrangement=plan.work_arrangement,
    )
    compensation = compute_compensation_metrics(
        deduped_postings,
        evidence=salary_records,
        default_currency=default_currency,
        preferred_currency=plan.preferred_currency,
    )
    top_skills, skills_dict, skills_by_posting = merge_skill_counts(deduped_postings, merged_raw_skills)
    postings_with_skills = sum(1 for skills in skills_by_posting.values() if skills)
    has_search_error = any(attempt.get("error") for attempt in attempts)

    insights = build_insights(
        demand,
        compensation,
        top_skills,
        postings_with_skills=postings_with_skills,
        skill_method=skill_method,
        has_search_error=has_search_error,
    )
    matches = state.get("title_matches", {})
    recommendations = build_recommendations(
        plan.titles, attempts, top_skills, compensation, title_matches=matches,
    )
    outlook = build_hiring_outlook(demand, top_skills)

    evidence_postings = [
        PostingEvidence(
            source_id=posting.source_id,
            original_currency=posting.original_currency,
            original_period=posting.original_period,
            salary_calculation=salary_records[posting.source_id],
            age_days=(max(0, (generated.date() - stamp).days)
                      if (stamp := parse_posting_date(posting.posted_at)) else None),
            matched_title=matches.get(posting.source_id),
            skill_evidence=skill_evidence.get(posting.source_id, []),
            title=posting.title,
            employer=posting.employer,
            posted_at=posting.posted_at,
            source_url=posting.source_url,
            salary_min=posting.salary_min,
            salary_max=posting.salary_max,
            salary_currency=posting.salary_currency,
            salary_period=posting.salary_period,
            salary_is_predicted=posting.salary_is_predicted,
            skills=skills_by_posting.get(posting.source_id, []),
        )
        for posting in deduped_postings
    ]

    role = plan.title_query
    location = plan.location
    return MarketBrief(
        generated_at=generated.isoformat(),
        country=plan.country,
        role=role,
        location=location,
        seniority=plan.seniority,
        work_arrangement=plan.work_arrangement,
        preferred_currency=plan.preferred_currency,
        source=source,
        posting_count=demand.posting_count,
        posting_shortfall=demand.posting_shortfall,
        skills=skills_dict,
        summary="",
        summary_source="llm",
        analysis_window_days=analysis_window_days,
        demand=demand,
        compensation=compensation,
        top_skills=top_skills,
        insights=insights,
        recommendations=recommendations,
        hiring_outlook=outlook,
        run_notes=_build_run_notes(state, plan, demand, compensation, skill_method, notices),
        evidence_postings=evidence_postings,
    )

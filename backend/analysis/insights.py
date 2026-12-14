from backend.brief import (
    CompensationMetrics,
    ConfidenceLevel,
    DemandMetrics,
    Insight,
    SkillCount,
    SkillExtractionMethod,
    format_amount,
    format_percent,
)


def build_insights(
    demand: DemandMetrics,
    compensation: CompensationMetrics,
    top_skills: list[SkillCount],
    *,
    postings_with_skills: int,
    skill_method: SkillExtractionMethod,
    has_search_error: bool,
) -> list[Insight]:
    n = demand.posting_count
    sample_caveat = " Fictional sample dataset." if demand.source == "sample" else ""
    insights = [
        _demand_insight(demand, n, sample_caveat, has_search_error),
        _salary_disclosure_insight(compensation, n, sample_caveat),
        _compensation_insight(compensation, n, sample_caveat),
        _skills_insight(top_skills, postings_with_skills, n, sample_caveat),
    ]

    if has_search_error:
        for insight in insights:
            if insight.confidence == "High":
                insight.confidence = "Medium"
                insight.rationale += " Partial search results limit confidence to Medium."
    return insights


def _demand_insight(demand: DemandMetrics, n: int, sample_caveat: str, has_search_error: bool) -> Insight:
    date_cov = (demand.recency.dated_postings / n) if n else 0.0
    emp_cov = (demand.known_employer_count / n) if n else 0.0
    if n >= 50 and date_cov >= 0.7 and emp_cov >= 0.7 and not has_search_error:
        demand_conf: ConfidenceLevel = "High"
        demand_rationale = f"{n} unique postings with strong date ({format_percent(date_cov)}) and employer coverage."
    elif n >= 15:
        demand_conf = "Medium"
        caveats = []
        if n < 50:
            caveats.append(f"moderate sample size ({n} postings)")
        if has_search_error:
            caveats.append("partial provider error occurred")
        if date_cov < 0.7 or emp_cov < 0.7:
            caveats.append("incomplete date or employer metadata")
        demand_rationale = "Medium confidence due to " + "; ".join(caveats) + "."
    else:
        demand_conf = "Low"
        demand_rationale = f"Thin sample ({n} unique posting(s); ≥15 needed for Medium, ≥50 for High)."

    if n == 0:
        demand_finding = f"No unique relevant postings were retrieved across the {demand.analysis_window_days}-day window."
    else:
        recency_part = (
            f"{demand.recency.last_7_days} posted in the last 7 days and {demand.recency.last_30_days} in the last 30 days"
            if demand.recency.dated_postings
            else "posting dates were unavailable"
        )
        employer_part = (
            f" led by {demand.top_employers[0].name} ({demand.top_employers[0].count})"
            if demand.top_employers
            else ""
        )
        demand_finding = (
            f"Found {n:,} unique relevant postings over the last {demand.analysis_window_days} days "
            f"({recency_part}) across {demand.unique_employer_count} known employer(s){employer_part}."
        )
        if demand.api_reported_count is not None:
            demand_finding += (
                f" Adzuna reported up to {demand.api_reported_count:,} unfiltered matches before "
                "title-relevance filtering and deduplication."
            )
    return Insight(
        category="demand",
        title="Hiring volume and recency",
        finding=demand_finding,
        confidence=demand_conf,
        supporting_postings=n,
        denominator_postings=n,
        rationale=demand_rationale + sample_caveat,
    )


def _salary_disclosure_insight(compensation: CompensationMetrics, n: int, sample_caveat: str) -> Insight:
    if n >= 50:
        disc_conf: ConfidenceLevel = "High"
        disc_rationale = f"Measured across {n} analyzed postings."
    elif n >= 15:
        disc_conf = "Medium"
        disc_rationale = f"Measured across a moderate sample of {n} analyzed postings."
    else:
        disc_conf = "Low"
        disc_rationale = f"Small sample ({n} analyzed posting(s))."

    disc_finding = (
        f"{format_percent(compensation.disclosure_rate)} of analyzed postings "
        f"({compensation.disclosed_count} of {n}) included employer-disclosed pay."
    )
    if compensation.predicted_excluded_count > 0:
        disc_finding += f" Excluded {compensation.predicted_excluded_count} predicted salary estimate(s)."
    return Insight(
        category="compensation",
        title="Salary disclosure rate",
        finding=disc_finding,
        confidence=disc_conf,
        supporting_postings=compensation.disclosed_count,
        denominator_postings=n,
        rationale=disc_rationale + sample_caveat,
    )


def _compensation_insight(compensation: CompensationMetrics, n: int, sample_caveat: str) -> Insight:
    c_n = compensation.comparable_count
    if compensation.median is not None and compensation.p25 is not None and compensation.p75 is not None:
        coverage = (c_n / n) if n else 0.0
        spread = (compensation.p75 - compensation.p25) / compensation.median if compensation.median > 0 else 1.0
        if c_n >= 25 and coverage >= 0.25 and spread <= 0.60:
            pay_conf: ConfidenceLevel = "High"
            pay_rationale = (
                f"{c_n} comparable {compensation.currency} observations ({format_percent(coverage)} coverage) "
                f"with consistent spread (IQR/median {spread:.2f})."
            )
        elif c_n >= 10:
            pay_conf = "Medium"
            notes = [f"{c_n} comparable {compensation.currency} observations"]
            if spread > 0.60:
                notes.append(f"wide middle-50% spread (IQR/median {spread:.2f})")
            if coverage < 0.25:
                notes.append(f"low disclosure coverage ({format_percent(coverage)})")
            pay_rationale = "Medium confidence: " + "; ".join(notes) + "."
        else:
            pay_conf = "Low"
            pay_rationale = (
                f"Small comparable salary sample ({c_n} {compensation.currency} postings; "
                "≥10 needed for Medium, ≥25 for High)."
            )
        pay_finding = (
            f"Median annual pay is {format_amount(compensation.median, compensation.currency)} "
            f"(middle 50%: {format_amount(compensation.p25, compensation.currency)} – "
            f"{format_amount(compensation.p75, compensation.currency)}) across {c_n} comparable postings."
        )
    else:
        pay_conf = "Low"
        pay_finding = f"Salary benchmark withheld: {compensation.withheld_reason}"
        pay_rationale = "Insufficient comparable salary observations to report median or quartiles."
    return Insight(
        category="compensation",
        title="Annual compensation benchmark",
        finding=pay_finding,
        confidence=pay_conf,
        supporting_postings=c_n,
        denominator_postings=n,
        rationale=pay_rationale + sample_caveat,
    )


def _skills_insight(top_skills: list[SkillCount], postings_with_skills: int, n: int, sample_caveat: str) -> Insight:
    skill_cov = (postings_with_skills / n) if n else 0.0
    leader_count = top_skills[0].count if top_skills else 0
    skill_conf: ConfidenceLevel = "Low"
    if n >= 30 and skill_cov >= 0.60 and leader_count >= 10:
        skill_conf = "High"
    elif n >= 10 and skill_cov >= 0.25 and leader_count >= 3:
        skill_conf = "Medium"
    skill_rationale = (
        f"Skills appeared in {postings_with_skills}/{n} postings ({format_percent(skill_cov)} coverage). "
        f"The leading skill appeared in {leader_count} postings."
        if leader_count else "No skills identified in the retrieved descriptions."
    )

    if top_skills:
        leaders = ", ".join(f"{item.skill} ({item.count}/{n})" for item in top_skills[:3])
        skill_finding = f"Most requested skills are {leaders}."
    else:
        skill_finding = "No concrete requested skills were extracted from the analyzed postings."
    return Insight(
        category="skills",
        title="Top requested skills",
        finding=skill_finding,
        confidence=skill_conf,
        supporting_postings=postings_with_skills,
        denominator_postings=n,
        rationale=skill_rationale + sample_caveat,
    )

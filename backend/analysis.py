"""Deterministic market demand, compensation, skill, confidence, and outlook analytics."""

import re
import statistics
from collections import Counter, defaultdict
from datetime import UTC, date, datetime

from backend.brief import (
    CompensationMetrics,
    ConfidenceLevel,
    DemandMetrics,
    EmployerCount,
    HiringOutlook,
    Insight,
    JobPosting,
    MarketBrief,
    PostingSource,
    RecencyMetrics,
    Recommendations,
    SalaryBandRecommendation,
    SalaryPeriod,
    SalaryCalculation,
    SkillCount,
    SkillExtractionMethod,
    WorkArrangement,
    format_amount,
    format_percent,
)
from backend.skills import dedupe_posting_skills

MIN_COMPARABLE_SALARIES = 3
PERIOD_MULTIPLIERS: dict[SalaryPeriod, float] = {
    "annual": 1.0,
    "monthly": 12.0,
    "weekly": 52.0,
    "daily": 260.0,
    "hourly": 2080.0,
}

_HOURLY_CUE = re.compile(r"(?:\bper\s+hour\b|/\s*(?:hr|hour)\b|\bhourly\b)", re.IGNORECASE)
_DAILY_CUE = re.compile(r"(?:\bper\s+day\b|/\s*day\b|\bdaily\s+rate\b)", re.IGNORECASE)
_WEEKLY_CUE = re.compile(r"(?:\bper\s+week\b|/\s*(?:wk|week)\b|\bweekly\b)", re.IGNORECASE)
_MONTHLY_CUE = re.compile(r"(?:\bper\s+month\b|/\s*(?:mo|month)\b|\bmonthly\b)", re.IGNORECASE)
_ANNUAL_CUE = re.compile(r"(?:\bper\s+year\b|\bper\s+annum\b|/\s*(?:yr|year)\b|\bannual(?:ly)?\b|\bp\.?\s*a\.?\b)", re.IGNORECASE)
_ARRANGEMENT_CUES: dict[WorkArrangement, re.Pattern[str]] = {
    "remote": re.compile(r"\b(?:remote|work\s+from\s+home|wfh|distributed|telecommute)\b", re.IGNORECASE),
    "hybrid": re.compile(r"\bhybrid\b", re.IGNORECASE),
    "onsite": re.compile(r"\b(?:on[- ]?site|in[- ]?office|in[- ]?person)\b", re.IGNORECASE),
}


def parse_posting_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def compute_demand_metrics(
    postings: list[JobPosting],
    *,
    source: PostingSource,
    target_postings: int,
    analysis_window_days: int,
    api_reported_count: int | None = None,
    work_arrangement: WorkArrangement | None = None,
    today: date | None = None,
) -> DemandMetrics:
    ref_date = today or datetime.now(UTC).date()
    posting_count = len(postings)
    dated_postings = 0
    undated_postings = 0
    last_7_days = 0
    last_30_days = 0
    older_than_30_days = 0
    parsed_dates: list[date] = []
    arrangement_cue = _ARRANGEMENT_CUES.get(work_arrangement) if work_arrangement else None
    arrangement_matches = 0 if arrangement_cue else None

    employer_counts: Counter[str] = Counter()
    employer_labels: dict[str, Counter[str]] = defaultdict(Counter)
    known_employer_count = 0

    for posting in postings:
        if arrangement_cue is not None and arrangement_cue.search(f"{posting.title}\n{posting.description}"):
            assert arrangement_matches is not None
            arrangement_matches += 1
        posted_date = parse_posting_date(posting.posted_at)
        if posted_date is not None:
            dated_postings += 1
            parsed_dates.append(posted_date)
            age_days = max(0, (ref_date - posted_date).days)
            if age_days <= 7:
                last_7_days += 1
                last_30_days += 1
            elif age_days <= 30:
                last_30_days += 1
            else:
                older_than_30_days += 1
        else:
            undated_postings += 1

        if posting.employer:
            cleaned = " ".join(posting.employer.split())
            if cleaned:
                known_employer_count += 1
                key = cleaned.casefold()
                employer_counts[key] += 1
                employer_labels[key][cleaned] += 1

    top_employers: list[EmployerCount] = []
    if posting_count > 0:
        ranked = sorted(
            employer_counts.items(),
            key=lambda item: (-item[1], item[0]),
        )[:5]
        for key, count in ranked:
            label = sorted(employer_labels[key].items(), key=lambda item: (-item[1], item[0]))[0][0]
            top_employers.append(
                EmployerCount(
                    name=label,
                    count=count,
                    share=round(count / posting_count, 4),
                )
            )

    recency = RecencyMetrics(
        dated_postings=dated_postings,
        undated_postings=undated_postings,
        last_7_days=last_7_days,
        last_30_days=last_30_days,
        older_than_30_days=older_than_30_days,
        earliest_date=min(parsed_dates).isoformat() if parsed_dates else None,
        latest_date=max(parsed_dates).isoformat() if parsed_dates else None,
        share_last_7_days=round(last_7_days / dated_postings, 4) if dated_postings else None,
        share_last_30_days=round(last_30_days / dated_postings, 4) if dated_postings else None,
    )

    return DemandMetrics(
        posting_count=posting_count,
        target_postings=target_postings,
        posting_shortfall=max(0, target_postings - posting_count),
        api_reported_count=api_reported_count,
        work_arrangement_matches=arrangement_matches,
        source=source,
        analysis_window_days=analysis_window_days,
        recency=recency,
        top_employers=top_employers,
        known_employer_count=known_employer_count,
        unique_employer_count=len(employer_counts),
    )


def _normalize_pay(posting: JobPosting, default_currency: str | None) -> SalaryCalculation:
    low, high = posting.salary_min, posting.salary_max
    row = SalaryCalculation(currency=(posting.salary_currency or default_currency or "").strip().upper() or None)
    if posting.salary_period:
        row.period, row.period_source = posting.salary_period, "explicit"
    if low is None and high is None:
        row.exclusion_reason = "No pay listed"
    elif posting.salary_is_predicted:
        row.exclusion_reason = "Predicted pay"
    elif ((low is not None and low <= 0) or (high is not None and high <= 0)
          or (low is not None and high is not None and low > high)):
        row.exclusion_reason = "Invalid salary bounds"
    elif not row.currency:
        row.exclusion_reason = "Unknown currency"
    if row.exclusion_reason:
        return row

    amount = (low + high) / 2 if low is not None and high is not None else (low or high)
    assert amount is not None
    if row.period is None and not posting.original_period:
        text = f"{posting.title} {posting.description}"
        cues: dict[SalaryPeriod, re.Pattern[str]] = {
            "annual": _ANNUAL_CUE, "monthly": _MONTHLY_CUE, "weekly": _WEEKLY_CUE,
            "daily": _DAILY_CUE, "hourly": _HOURLY_CUE,
        }
        matches = [name for name, pattern in cues.items() if pattern.search(text)]
        if len(matches) == 1:
            period = matches[0]
            # A mention of "monthly reporting" or "40 hours per week" alone
            # cannot establish a subannual pay rate.
            cue_near_pay = any(
                re.search(r"(?:\b(?:pay|paid|paying|rate|salary|wage|compensation)\b|[$€£₹]|\d[\d,.]*\s*$)",
                          text[max(0, m.start() - 25):m.start()], re.I)
                or re.match(r"\s*(?:pay|rate|salary|wage|compensation|[$€£₹]|\d)", text[m.end():], re.I)
                for m in cues[period].finditer(text)
            )
            if (period == "annual" or (cue_near_pay and (
                    (period == "hourly" and amount < 1000) or (period == "daily" and 50 <= amount < 1000)
                    or period in ("weekly", "monthly")))):
                row.period, row.period_source = period, "inferred"
        elif not matches and amount >= 1000:
            row.period, row.period_source = "annual", "assumed"
    if row.period is None:
        row.exclusion_reason = "Unclear or conflicting pay period"
        return row
    row.multiplier = PERIOD_MULTIPLIERS[row.period]
    row.annual_amount = amount * row.multiplier
    return row


def compute_compensation_metrics(
    postings: list[JobPosting], *, default_currency: str | None = None, preferred_currency: str | None = None,
    evidence: dict[str, SalaryCalculation] | None = None,
) -> CompensationMetrics:
    preferred = (preferred_currency or "").strip().upper() or None
    analyzed = len(postings)
    records = [_normalize_pay(posting, default_currency) for posting in postings]
    if evidence is not None:
        evidence.update((posting.source_id, row) for posting, row in zip(postings, records))
    excluded = Counter(row.exclusion_reason for row in records)
    predicted_excluded = excluded["Predicted pay"]
    disclosed_count = analyzed - predicted_excluded - excluded["No pay listed"]
    invalid_bounds_excluded = excluded["Invalid salary bounds"]
    missing_currency_excluded = excluded["Unknown currency"]
    ambiguous_period_excluded = excluded["Unclear or conflicting pay period"]
    excluded_incomparable = invalid_bounds_excluded + missing_currency_excluded + ambiguous_period_excluded
    candidates: dict[str, list[SalaryCalculation]] = defaultdict(list)
    for row in records:
        if row.currency and row.annual_amount is not None:
            candidates[row.currency].append(row)

    preferred_applied = bool(preferred and preferred in candidates)
    preferred_missing = bool(preferred and candidates and not preferred_applied)
    selected_currency = preferred if preferred_applied else min(
        candidates, key=lambda code: (-len(candidates[code]), code != default_currency, code), default=None,
    )
    selected_records = candidates[selected_currency] if selected_currency else []
    excluded_currencies = {code: len(group) for code, group in sorted(candidates.items()) if code != selected_currency}
    excluded_incomparable += sum(excluded_currencies.values())

    for row in records:
        if row.annual_amount is None:
            continue
        if row.currency != selected_currency:
            row.exclusion_reason = f"Outside the {selected_currency} benchmark"
            continue
        row.comparable = True
        row.included = len(selected_records) >= MIN_COMPARABLE_SALARIES
        if not row.included:
            row.exclusion_reason = "Fewer than three comparable salaries"
    selected = [post for post, row in zip(postings, records) if row.comparable]
    assumptions: list[str] = []
    if preferred_applied and selected_currency:
        assumptions.append(
            f"Prioritized requested preferred currency ({selected_currency}) for comparable salary estimates."
        )
    if preferred_missing and preferred and selected_currency:
        assumptions.append(
            f"Preferred currency ({preferred}) had no disclosed postings; reported observed {selected_currency} "
            "salaries without applying unverified FX conversion."
        )
    if any(p.salary_min and p.salary_max and p.salary_min != p.salary_max for p in selected):
        assumptions.append("Salary ranges use the midpoint of the stated minimum and maximum.")
    if any(p.salary_min is None or p.salary_max is None for p in selected):
        assumptions.append("Single-bound disclosures use the stated minimum or maximum.")
    if any(r.period == "hourly" for r in selected_records):
        assumptions.append("Hourly pay converted to annual at 2,080 hours/year (40 hours/week × 52 weeks).")
    if any(r.period == "daily" for r in selected_records):
        assumptions.append("Daily pay converted to annual at 260 workdays/year (5 days/week × 52 weeks).")
    if any(r.period == "weekly" for r in selected_records):
        assumptions.append("Weekly pay converted to annual at 52 weeks/year.")
    if any(r.period == "monthly" for r in selected_records):
        assumptions.append("Monthly pay converted to annual at 12 months/year.")
    if any(r.period_source == "assumed" for r in selected_records):
        assumptions.append("Structured salary fields without an explicit pay period were treated as annual.")
    if predicted_excluded > 0:
        assumptions.append(
            f"Excluded {predicted_excluded} Adzuna-predicted salary estimate(s) from employer-disclosed pay."
        )
    if excluded_currencies and selected_currency:
        summary = ", ".join(f"{count} {curr}" for curr, count in sorted(excluded_currencies.items()))
        assumptions.append(
            f"Excluded mixed-currency disclosures ({summary}) to keep estimates in {selected_currency}."
        )
    if ambiguous_period_excluded > 0:
        assumptions.append(
            f"Excluded {ambiguous_period_excluded} salary disclosure(s) with an unclear or conflicting pay period."
        )
    if invalid_bounds_excluded > 0:
        assumptions.append(
            f"Excluded {invalid_bounds_excluded} salary disclosure(s) with non-positive or inverted bounds."
        )
    if missing_currency_excluded > 0:
        assumptions.append(
            f"Excluded {missing_currency_excluded} salary disclosure(s) with unknown currency."
        )

    values = [r.annual_amount for r in selected_records if r.annual_amount is not None]
    comparable_count = len(values)
    disclosure_rate = round(disclosed_count / analyzed, 4) if analyzed > 0 else 0.0

    if comparable_count >= MIN_COMPARABLE_SALARIES:
        q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
        spread = q3 - q1
        extreme = sum(value < q1 - 3 * spread or value > q3 + 3 * spread for value in values)
        if extreme:
            assumptions.append(f"Retained {extreme} unusually distant salary observation(s) beyond the outer IQR fences.")
        return CompensationMetrics(
            analyzed_postings=analyzed,
            disclosed_count=disclosed_count,
            predicted_excluded_count=predicted_excluded,
            disclosure_rate=disclosure_rate,
            comparable_count=comparable_count,
            excluded_incomparable_count=excluded_incomparable,
            currency=selected_currency,
            pay_period="annual",
            median=round(statistics.median(values), 2),
            p25=round(q1, 2),
            p75=round(q3, 2),
            min_observed=round(min(values), 2),
            max_observed=round(max(values), 2),
            withheld_reason=None,
            conversion_assumptions=assumptions,
        )

    if analyzed == 0:
        withheld_reason = "No postings were available to analyze compensation."
    elif disclosed_count == 0:
        if predicted_excluded > 0:
            withheld_reason = (
                f"No employer-disclosed salaries were found ({predicted_excluded} predicted estimate(s) excluded)."
            )
        else:
            withheld_reason = "No employer-disclosed salaries were found in the analyzed postings."
    else:
        currency_note = f" {selected_currency}" if selected_currency else ""
        withheld_reason = (
            f"Only {comparable_count} comparable{currency_note} salary observation(s) available "
            f"(minimum {MIN_COMPARABLE_SALARIES} required for median and middle 50% estimates)."
        )

    return CompensationMetrics(
        analyzed_postings=analyzed,
        disclosed_count=disclosed_count,
        predicted_excluded_count=predicted_excluded,
        disclosure_rate=disclosure_rate,
        comparable_count=comparable_count,
        excluded_incomparable_count=excluded_incomparable,
        currency=selected_currency,
        pay_period="annual",
        withheld_reason=withheld_reason,
        conversion_assumptions=assumptions,
    )


def merge_skill_counts(
    postings: list[JobPosting],
    posting_skills: dict[str, list[str]],
) -> tuple[list[SkillCount], dict[str, int], dict[str, list[str]]]:
    unique_ids: list[str] = []
    seen_ids: set[str] = set()
    for posting in postings:
        if posting.source_id not in seen_ids:
            seen_ids.add(posting.source_id)
            unique_ids.append(posting.source_id)

    posting_count = len(unique_ids)
    # First pass: determine canonical casing per lowercase key across batches.
    label_votes: dict[str, Counter[str]] = defaultdict(Counter)
    cleaned_per_posting: dict[str, list[str]] = {}
    for source_id in unique_ids:
        skills = dedupe_posting_skills(posting_skills.get(source_id, []))
        cleaned_per_posting[source_id] = skills
        for skill in skills:
            label_votes[skill.casefold()][skill] += 1

    canonical_labels = {
        key: sorted(votes.items(), key=lambda item: (-item[1], item[0]))[0][0]
        for key, votes in label_votes.items()
    }

    counts: Counter[str] = Counter()
    normalized_by_posting: dict[str, list[str]] = {}
    for source_id in unique_ids:
        unique_skills = sorted(
            {canonical_labels[skill.casefold()] for skill in cleaned_per_posting[source_id]},
            key=lambda item: (item.casefold(), item),
        )
        normalized_by_posting[source_id] = unique_skills
        counts.update(unique_skills)

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))
    skill_counts = [
        SkillCount(
            skill=skill,
            count=count,
            share=round(count / posting_count, 4) if posting_count else 0.0,
        )
        for skill, count in ranked
    ]
    return skill_counts, dict(ranked), normalized_by_posting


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
    insights: list[Insight] = []

    # 1. Demand insight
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
    insights.append(Insight(
        category="demand",
        title="Hiring volume and recency",
        finding=demand_finding,
        confidence=demand_conf,
        supporting_postings=n,
        denominator_postings=n,
        rationale=demand_rationale + sample_caveat,
    ))

    # 2. Salary disclosure insight (denominator = all analyzed postings)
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
    insights.append(Insight(
        category="compensation",
        title="Salary disclosure rate",
        finding=disc_finding,
        confidence=disc_conf,
        supporting_postings=compensation.disclosed_count,
        denominator_postings=n,
        rationale=disc_rationale + sample_caveat,
    ))

    # 3. Compensation benchmark insight (supporting = comparable_count)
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
    insights.append(Insight(
        category="compensation",
        title="Annual compensation benchmark",
        finding=pay_finding,
        confidence=pay_conf,
        supporting_postings=c_n,
        denominator_postings=n,
        rationale=pay_rationale + sample_caveat,
    ))

    # 4. Skills insight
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
    insights.append(Insight(
        category="skills",
        title="Top requested skills",
        finding=skill_finding,
        confidence=skill_conf,
        supporting_postings=postings_with_skills,
        denominator_postings=n,
        rationale=skill_rationale + sample_caveat,
    ))

    if has_search_error:
        for insight in insights:
            if insight.confidence == "High":
                insight.confidence = "Medium"
                insight.rationale += " Partial search results limit confidence to Medium."
    return insights


def build_recommendations(
    planned_titles: list[str],
    search_attempts: list[dict],
    top_skills: list[SkillCount],
    compensation: CompensationMetrics,
    *, title_matches: dict[str, str] | None = None,
) -> Recommendations:
    title_hits = Counter(title_matches.values()) if title_matches is not None else Counter()
    if title_matches is None:  # Legacy callers only have per-query counts.
        for attempt in search_attempts:
            title_hits[str(attempt["title_query"])] += int(attempt["new_relevant_postings"])

    if title_hits and any(count > 0 for count in title_hits.values()):
        order = {title: index for index, title in enumerate(planned_titles)}
        recommended_title = sorted(
            title_hits.items(),
            key=lambda item: (-item[1], order.get(item[0], 999), item[0]),
        )[0][0]
        hits = title_hits[recommended_title]
        title_rationale = f"Matched the highest volume of unique relevant postings ({hits}) among approved titles."
    else:
        recommended_title = planned_titles[0] if planned_titles else "Target Role"
        title_rationale = "Primary requested title from the search plan."

    highlight = [item.skill for item in top_skills[:5]]
    if highlight:
        skills_rationale = f"Lead job copy and screening with the top {len(highlight)} most frequently requested skills."
    else:
        skills_rationale = "Insufficient skill mentions in posting descriptions to prioritize specific skills."

    if compensation.median is not None and compensation.p25 is not None and compensation.p75 is not None:
        salary_band = SalaryBandRecommendation(
            available=True,
            currency=compensation.currency,
            pay_period=compensation.pay_period,
            low=compensation.p25,
            median=compensation.median,
            high=compensation.p75,
            supporting_postings=compensation.comparable_count,
            reason=(
                f"Anchored to the middle 50% ({format_amount(compensation.p25, compensation.currency)} – "
                f"{format_amount(compensation.p75, compensation.currency)}) across "
                f"{compensation.comparable_count} comparable {compensation.currency} postings."
            ),
        )
    else:
        salary_band = SalaryBandRecommendation(
            available=False,
            currency=compensation.currency,
            pay_period=None,
            supporting_postings=compensation.comparable_count,
            reason=compensation.withheld_reason or "Insufficient comparable salary observations.",
        )

    return Recommendations(
        recommended_title=recommended_title,
        title_rationale=title_rationale,
        skills_to_highlight=highlight,
        skills_rationale=skills_rationale,
        salary_band=salary_band,
    )


def can_use_recency(demand: DemandMetrics) -> bool:
    return (demand.analysis_window_days > 30 and demand.posting_count > 0
            and demand.recency.dated_postings * 10 >= 7 * demand.posting_count)


def permitted_outlooks(demand: DemandMetrics, partial: bool = False) -> list[str]:
    n = demand.posting_count
    if n == 0:
        return ["Favourable"]
    if n < 50:
        return ["Favourable", "Competitive"]
    recent = (can_use_recency(demand) and demand.unique_employer_count >= 10
              and demand.recency.last_30_days * 5 >= demand.recency.dated_postings * 3)
    if not partial and (n >= 100 or recent):
        return ["Competitive", "Hard to fill"]
    return ["Competitive"]


def build_hiring_outlook(demand: DemandMetrics, top_skills: list[SkillCount]) -> HiringOutlook:
    n = demand.posting_count
    allowed = permitted_outlooks(demand)
    employers = demand.unique_employer_count
    employer_note = "Employer names were unavailable."
    if employers:
        noun = "employer" if employers == 1 else "employers"
        employer_note = f"The sample identifies {employers:,} distinct {noun}."

    if "Hard to fill" in allowed:
        return HiringOutlook(
            label="Hard to fill",
            reason=(
                f"High posting volume ({n:,} listings) suggests hiring pressure. {employer_note}"
            ),
        )
    if n >= 20:
        skill_note = f" centered on {top_skills[0].skill}" if top_skills else ""
        return HiringOutlook(
            label="Competitive",
            reason=(
                f"The {n:,} postings{skill_note} suggest moderate hiring pressure. {employer_note}"
            ),
        )
    if n == 0:
        return HiringOutlook(
            label="Favourable",
            reason=(
                "Zero competing postings observed in this window (low observed employer competition, "
                "but evidence is absent and strictly directional)."
            ),
        )
    return HiringOutlook(
        label="Favourable",
        reason=(
            f"Only {n:,} {'posting' if n == 1 else 'postings'} appeared in this window. "
            f"{employer_note} The small sample limits confidence."
        ),
    )


def build_fallback_summary(
    role: str,
    location: str,
    demand: DemandMetrics,
    compensation: CompensationMetrics,
    top_skills: list[SkillCount],
    outlook: HiringOutlook,
) -> str:
    n = demand.posting_count
    if demand.source == "adzuna":
        unit = "posting" if n == 1 else "postings"
        s1 = (
            f"Adzuna returned {n:,} unique relevant {unit} for {role} in {location} "
            f"over the last {demand.analysis_window_days} days."
        )
    elif n > 0:
        s1 = (
            f"Analyzed {n:,} fictional sample postings for {role} in {location} "
            f"(last {demand.analysis_window_days} days)."
        )
    else:
        return f"No sample postings are available for {role} in {location}. There is insufficient evidence for a market assessment."

    if n == 0:
        return (
            f"{s1} Salary benchmarks and top skill rankings are unavailable because no matching postings were found."
        )

    parts = [s1]
    if top_skills:
        leaders = ", ".join(item.skill for item in top_skills[:3])
        parts.append(f"Leading skills included {leaders}." if len(top_skills) > 1 else f"The leading skill was {leaders}.")

    if compensation.median is not None and compensation.p25 is not None and compensation.p75 is not None:
        parts.append(
            f"Employer-disclosed pay appeared in {format_percent(compensation.disclosure_rate)} of postings, "
            f"with an annual median of {format_amount(compensation.median, compensation.currency)} "
            f"(n={compensation.comparable_count}) and a directional outlook of “{outlook.label}”."
        )
    else:
        parts.append(
            f"Salary disclosure was {format_percent(compensation.disclosure_rate)} "
            f"({compensation.disclosed_count}/{n}), pay estimates were withheld due to thin comparable data, "
            f"and the directional outlook is {outlook.label.lower()}."
        )
    return " ".join(parts)


def interpretation_options(brief: MarketBrief) -> dict[str, dict[str, str]]:
    """Offer only statements supported by the current aggregate evidence."""
    demand = brief.demand
    pay = brief.compensation
    recs = brief.recommendations
    demand_options = {"volume": f"the directional outlook is {brief.hiring_outlook.label.lower()}"}
    if demand.unique_employer_count == 1:
        demand_options["employers"] = "one employer was identified"
    elif demand.unique_employer_count:
        demand_options["employers"] = f"{demand.unique_employer_count} distinct employers were identified"
    if demand.recency.share_last_30_days is not None and brief.analysis_window_days > 30:
        demand_options["recency"] = f"{format_percent(demand.recency.share_last_30_days)} of dated listings appeared in the last 30 days"
    pay_options = {"disclosure": f"Employers disclosed pay in {format_percent(pay.disclosure_rate)} of postings"}
    priorities = {"title": f"Use {recs.recommended_title} as the advertised title"}
    if recs.salary_band.available:
        median = format_amount(pay.median, pay.currency)
        low = format_amount(pay.p25, pay.currency)
        high = format_amount(pay.p75, pay.currency)
        pay_options["median"] = f"Median annual pay was {median} across {pay.comparable_count} comparable postings"
        pay_options["range"] = f"The middle half of annual pay ranged from {low} to {high} across {pay.comparable_count} comparable postings"
        if pay.comparable_count >= 10:
            priorities["pay"] = "Check the proposed pay band against the observed middle 50% before publishing"
    skills = {"insufficient": "the sample gives too little evidence to rank skills"}
    if brief.top_skills:
        first = brief.top_skills[0]
        unit = "posting" if first.count == 1 else "postings"
        skills = {"leader": f"{first.skill} appeared in {first.count} {unit}"}
        if len(brief.top_skills) > 1:
            skills["cluster"] = "the leading skills included " + ", ".join(s.skill for s in brief.top_skills[:3])
        priorities["skills"] = f"Highlight {first.skill} early in the job description"
    return {"demand": demand_options, "compensation": pay_options, "skills": skills, "priority": priorities}

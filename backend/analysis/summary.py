from backend.brief import (
    CompensationMetrics,
    DemandMetrics,
    HiringOutlook,
    MarketBrief,
    SkillCount,
    format_amount,
    format_percent,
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

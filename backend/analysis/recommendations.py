from collections import Counter

from backend.brief import (
    CompensationMetrics,
    Recommendations,
    SalaryBandRecommendation,
    SkillCount,
    format_amount,
)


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

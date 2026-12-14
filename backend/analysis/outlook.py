from backend.brief import DemandMetrics, HiringOutlook, SkillCount

from .demand import can_use_recency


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

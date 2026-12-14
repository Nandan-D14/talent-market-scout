from typing import Any

from backend.brief import MarketBrief


def _brief_overview(artifact: dict[str, Any]) -> dict[str, Any]:
    brief = MarketBrief.model_validate(artifact["brief"])
    comp = brief.compensation
    return {
        "id": artifact["id"],
        "version": artifact["version"],
        "title": artifact["title"],
        "role": brief.role,
        "location": brief.location,
        "source": brief.source,
        "analysis_window_days": brief.analysis_window_days,
        "posting_count": brief.posting_count,
        "api_reported_count": brief.demand.api_reported_count,
        "top_employers": [emp.model_dump() for emp in brief.demand.top_employers[:5]],
        "top_skills": [skill.model_dump() for skill in brief.top_skills[:8]],
        "compensation": {
            "disclosure_rate": comp.disclosure_rate,
            "disclosed_count": comp.disclosed_count,
            "comparable_count": comp.comparable_count,
            "currency": comp.currency,
            "median": comp.median,
            "p25": comp.p25,
            "p75": comp.p75,
            "withheld_reason": comp.withheld_reason,
        },
        "hiring_outlook": brief.hiring_outlook.model_dump(),
    }


def build_followup_context(
    message: str,
    active_artifact: dict[str, Any],
    all_artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    brief = MarketBrief.model_validate(active_artifact["brief"])

    # Prioritize postings with salary or employer details within a compact context budget.
    prioritized_postings = sorted(
        brief.evidence_postings,
        key=lambda p: (
            0 if (p.salary_min is not None or p.salary_max is not None) and not p.salary_is_predicted else 1,
            0 if p.employer else 1,
            p.posted_at or "",
        ),
    )[:40]

    other_artifacts = [
        _brief_overview(item)
        for item in all_artifacts
        if item.get("id") != active_artifact.get("id")
    ]

    return {
        "question": message,
        "active_artifact": {
            "id": active_artifact["id"],
            "version": active_artifact["version"],
            "title": active_artifact["title"],
            "summary": brief.summary,
            "role": brief.role,
            "location": brief.location,
            "seniority": brief.seniority,
            "work_arrangement": brief.work_arrangement,
            "preferred_currency": brief.preferred_currency,
            "source": brief.source,
            "analysis_window_days": brief.analysis_window_days,
            "demand": brief.demand.model_dump(),
            "compensation": brief.compensation.model_dump(),
            "top_skills": [item.model_dump() for item in brief.top_skills[:12]],
            "insights": [item.model_dump() for item in brief.insights],
            "recommendations": brief.recommendations.model_dump(),
            "hiring_outlook": brief.hiring_outlook.model_dump(),
            "run_notes": brief.run_notes.model_dump(),
            "sample_evidence_postings": [
                {
                    "source_id": p.source_id,
                    "title": p.title,
                    "employer": p.employer,
                    "posted_at": p.posted_at,
                    "salary_min": p.salary_min,
                    "salary_max": p.salary_max,
                    "salary_currency": p.salary_currency,
                    "salary_period": p.salary_period,
                    "salary_is_predicted": p.salary_is_predicted,
                    "skills": p.skills[:8],
                    "source_url": p.source_url,
                }
                for p in prioritized_postings
            ],
        },
        "other_artifacts": other_artifacts,
    }

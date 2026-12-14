"""Deterministic follow-up helpers kept separate from live model calls."""

import re
from typing import Any

from backend.brief import MarketBrief, format_amount, format_percent

from .routing import FollowUpDecision, extract_window_override


_QA_ONLY_RE = re.compile(
    r"\b(draft|write|email|slack|memo|talking\s+points?|explain|why\s+(?:is|was|are|were)|"
    r"which\s+(?:employers?|companies|postings?|skills?)|who\s+is\s+hiring|"
    r"top\s+(?:employers?|companies|paying|skills?)|highest\s+pay(?:ing)?|"
    r"confidence|data\s+gaps?|assumptions?|summary|summarize|recap|caveats?|"
    r"links?|postings?\s+mentioning|salary\s+(?:disclosure|band|median|range))\b",
    re.IGNORECASE,
)
_REFINE_SEARCH_RE = re.compile(
    r"\b(?:search\s+(?:for|in)|scout|now\s+(?:check|try|search|look\s+at|do|for|in)|"
    r"check\s+(?:out\s+)?|try\s+|switch\s+to|change\s+(?:to|location|role|city|country|currency|window)|"
    r"widen\s+(?:to|the\s+window)|expand\s+(?:to|the\s+window)|"
    r"what\s+about|how\s+about|instead\s+of|another\s+(?:city|role|location|market|country)|"
    r"compare\s+(?:with|to|against))\b",
    re.IGNORECASE,
)
_ROLE_IN_LOCATION_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 /+#.-]{1,60}\s+in\s+[A-Za-z][A-Za-z ,.-]{1,60}$")


def _mentions_multiple_existing_artifacts(message: str, all_artifacts: list[dict[str, Any]]) -> bool:
    if len(all_artifacts) < 2:
        return False
    lower = message.casefold()
    matched = 0
    for artifact in all_artifacts:
        brief = artifact.get("brief") or {}
        location = str(brief.get("location", "")).strip().casefold()
        role = str(brief.get("role", "")).strip().casefold()
        if (location and location in lower) or (role and role in lower):
            matched += 1
    return matched >= 2


def fallback_classify_followup(
    message: str,
    active_brief: MarketBrief,
    all_artifacts: list[dict[str, Any]] | None = None,
) -> FollowUpDecision:
    text = message.strip()
    artifacts = all_artifacts or []

    # Comparing two markets already researched in this thread is an in-memory Q&A.
    if re.search(r"\b(compare|comparison|difference|versus|vs\.?)\b", text, re.IGNORECASE):
        if _mentions_multiple_existing_artifacts(text, artifacts):
            return FollowUpDecision(action="qa", reset_request=False)

    if _QA_ONLY_RE.search(text) and not _REFINE_SEARCH_RE.search(text):
        return FollowUpDecision(action="qa", reset_request=False)

    if extract_window_override(text) is not None and re.search(
        r"\b(widen|expand|search|try|use|switch|change|look|check|run|last)\b", text, re.IGNORECASE
    ):
        return FollowUpDecision(action="refine_search", reset_request=False)

    if _ROLE_IN_LOCATION_RE.match(text):
        same_role = active_brief.role.casefold() in text.casefold()
        same_loc = active_brief.location.casefold() in text.casefold()
        return FollowUpDecision(action="refine_search", reset_request=not (same_role or same_loc))

    if _REFINE_SEARCH_RE.search(text):
        # Reset only when both a new role and new location are stated together.
        has_both = bool(re.search(r"\b(?:for|as|hire|hiring)\b.+\bin\b", text, re.IGNORECASE))
        return FollowUpDecision(action="refine_search", reset_request=has_both)

    return FollowUpDecision(action="qa", reset_request=False)


def fallback_answer_followup(
    message: str,
    active_artifact: dict[str, Any],
    all_artifacts: list[dict[str, Any]],
) -> str:
    brief = MarketBrief.model_validate(active_artifact["brief"])
    comp = brief.compensation
    demand = brief.demand
    lower = message.casefold()

    # Cross-artifact comparison
    if len(all_artifacts) >= 2 and re.search(r"\b(compare|comparison|difference|versus|vs\.?)\b", lower):
        lines = ["Here is a side-by-side comparison of the briefs in this thread:"]
        for item in all_artifacts:
            b = MarketBrief.model_validate(item["brief"])
            c = b.compensation
            pay_str = (
                f"median {format_amount(c.median, c.currency)} (n={c.comparable_count})"
                if c.median is not None
                else "pay withheld"
            )
            top_skill = b.top_skills[0].skill if b.top_skills else "none identified"
            lines.append(
                f"- v{item['version']} ({b.role} — {b.location}): {b.posting_count:,} unique postings "
                f"({b.analysis_window_days}d), {pay_str}, top skill: {top_skill}, outlook: {b.hiring_outlook.label}."
            )
        return "\n".join(lines)

    # Client email / Slack update draft
    if re.search(r"\b(email|slack|draft|client|update|talking\s+points?|memo)\b", lower):
        pay_line = (
            f"Observed annual median is {format_amount(comp.median, comp.currency)} "
            f"(middle 50%: {format_amount(comp.p25, comp.currency)} – {format_amount(comp.p75, comp.currency)}, "
            f"n={comp.comparable_count} comparable postings)."
            if comp.median is not None and comp.p25 is not None and comp.p75 is not None
            else f"Salary disclosure was {format_percent(comp.disclosure_rate)} ({comp.disclosed_count}/{brief.posting_count}); "
            f"a pay band was withheld ({comp.withheld_reason or 'thin comparable data'})."
        )
        skills_line = (
            ", ".join(brief.recommendations.skills_to_highlight)
            if brief.recommendations.skills_to_highlight
            else "none stood out strongly in descriptions"
        )
        return (
            f"Subject: Market Snapshot — {brief.role} in {brief.location}\n\n"
            f"• Demand: {brief.posting_count:,} unique relevant postings over the last {brief.analysis_window_days} days "
            f"(directional outlook: {brief.hiring_outlook.label}).\n"
            f"• Compensation: {pay_line}\n"
            f"• Recommended positioning: Lead with title “{brief.recommendations.recommended_title}” "
            f"and highlight {skills_line}."
        )

    # Employers
    if re.search(r"\b(employer|employers|company|companies|who\s+is\s+hiring)\b", lower):
        if not demand.top_employers:
            return f"Employer names were unavailable across the {brief.posting_count:,} analyzed postings for {brief.role} in {brief.location}."
        ranked = ", ".join(f"{e.name} ({e.count}, {format_percent(e.share)})" for e in demand.top_employers)
        return (
            f"Across {demand.known_employer_count:,} postings with employer names ({demand.unique_employer_count:,} distinct employers), "
            f"the top hiring employers are: {ranked}."
        )

    # Salary / compensation
    if re.search(r"\b(salary|salaries|pay|compensation|band|median|highest\s+pay)\b", lower):
        if comp.median is not None and comp.p25 is not None and comp.p75 is not None:
            top_paid = sorted(
                [p for p in brief.evidence_postings if not p.salary_is_predicted and (p.salary_max or p.salary_min)],
                key=lambda p: p.salary_max or p.salary_min or 0.0,
                reverse=True,
            )[:3]
            examples = ""
            if top_paid:
                formatted = ", ".join(
                    f"{p.title} at {p.employer or 'Unknown'} ({format_amount(p.salary_max or p.salary_min or 0.0, p.salary_currency)})"
                    for p in top_paid
                )
                examples = f" Top observed disclosures: {formatted}."
            return (
                f"Salary disclosure is {format_percent(comp.disclosure_rate)} ({comp.disclosed_count}/{brief.posting_count} postings). "
                f"Across {comp.comparable_count} comparable {comp.currency} postings, annual median pay is "
                f"{format_amount(comp.median, comp.currency)} (middle 50%: {format_amount(comp.p25, comp.currency)} – "
                f"{format_amount(comp.p75, comp.currency)}).{examples}"
            )
        return (
            f"Salary disclosure is {format_percent(comp.disclosure_rate)} ({comp.disclosed_count}/{brief.posting_count} postings). "
            f"Pay benchmarks were withheld: {comp.withheld_reason}"
        )

    # Confidence / gaps / assumptions
    if re.search(r"\b(confidence|gap|gaps|caveat|assumption|why)\b", lower):
        insight_lines = [
            f"- {item.title}: {item.confidence} confidence ({item.supporting_postings}/{item.denominator_postings}) — {item.rationale}"
            for item in brief.insights
        ]
        gaps_note = (
            "\nData gaps: " + "; ".join(brief.run_notes.data_gaps[:3])
            if brief.run_notes.data_gaps
            else ""
        )
        return "Confidence breakdown for this brief:\n" + "\n".join(insight_lines) + gaps_note

    # Skills
    if re.search(r"\b(skill|skills|tech|stack|tools)\b", lower):
        if not brief.top_skills:
            return f"No concrete requested skills were extracted from the {brief.posting_count:,} analyzed postings."
        top = ", ".join(f"{s.skill} ({s.count}/{brief.posting_count}, {format_percent(s.share)})" for s in brief.top_skills[:6])
        return f"Top requested skills for {brief.role} in {brief.location}: {top}."

    # Default grounded summary
    return (
        f"Based on v{active_artifact['version']} ({brief.role} — {brief.location}): {brief.summary} "
        f"Directional outlook is {brief.hiring_outlook.label} ({brief.hiring_outlook.reason}). "
        "You can ask about top employers, compensation, skills, confidence caveats, draft a client email, or refine the search."
    )

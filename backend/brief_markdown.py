from __future__ import annotations

import re
from typing import TYPE_CHECKING

from backend.brief_format import format_amount, format_percent

if TYPE_CHECKING:
    from backend.brief import MarketBrief


MAX_MARKDOWN_SKILLS = 20


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def brief_filename(brief: MarketBrief, extension: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{brief.role}-{brief.location}".casefold()).strip("-")
    base = slug[:80] if slug else "market-brief"
    return f"talent-market-brief-{base}.{extension.lstrip('.')}"


def render_markdown(brief: MarketBrief) -> str:
    lines = [
        *_overview_lines(brief),
        *_demand_lines(brief),
        *_compensation_lines(brief),
        *_skill_lines(brief),
        *_recommendation_lines(brief),
        *_run_note_lines(brief),
    ]
    return "\n".join(lines) + "\n"


def _overview_lines(brief: MarketBrief) -> list[str]:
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
    return lines


def _demand_lines(brief: MarketBrief) -> list[str]:
    lines = [
        "",
        "## Market Demand",
        "",
        f"- **Unique relevant postings analyzed:** {brief.demand.posting_count:,}",
    ]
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
    return lines


def _compensation_lines(brief: MarketBrief) -> list[str]:
    comp = brief.compensation
    lines = [
        "",
        "## Compensation",
        "",
        f"- **Salary disclosure rate:** {format_percent(comp.disclosure_rate)} "
        f"({comp.disclosed_count:,} of {comp.analyzed_postings:,} analyzed postings)",
        f"- **Comparable observations:** {comp.comparable_count:,}"
        + (f" ({comp.currency}, {comp.pay_period})" if comp.currency else ""),
    ]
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
    return lines


def _skill_lines(brief: MarketBrief) -> list[str]:
    lines = [
        "",
        "## Requested Skills",
        "",
    ]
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
    return lines


def _recommendation_lines(brief: MarketBrief) -> list[str]:
    rec = brief.recommendations
    lines = [
        "",
        "## Recommendations",
        "",
        f"- **Job title:** `{rec.recommended_title}` — {rec.title_rationale}",
    ]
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
    return lines


def _run_note_lines(brief: MarketBrief) -> list[str]:
    notes = brief.run_notes
    lines = [
        "",
        "## Run Notes",
        "",
        f"- **Search scope:** {notes.search_scope}",
        f"- **Postings analyzed:** {notes.postings_analyzed:,}",
        f"- **Skill extraction method:** `{notes.skill_extraction_method}`",
    ]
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
    return lines

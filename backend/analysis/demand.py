import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime

from backend.brief import (
    DemandMetrics,
    EmployerCount,
    JobPosting,
    PostingSource,
    RecencyMetrics,
    WorkArrangement,
)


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


def can_use_recency(demand: DemandMetrics) -> bool:
    return (demand.analysis_window_days > 30 and demand.posting_count > 0
            and demand.recency.dated_postings * 10 >= 7 * demand.posting_count)

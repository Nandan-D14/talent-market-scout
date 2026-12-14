from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool

from backend.adzuna import AdzunaError
from backend.brief import JobPosting
from backend.relevance import best_title, conflicts, identity_keys, words
from backend.runs.schemas import SearchAttempt, SearchPlan
from backend.runs.support import emit_progress


@dataclass
class CandidateScreen:
    plan: SearchPlan
    scope: dict
    exclusions: dict[str, int]
    identities: set[tuple]
    candidates: list[dict[str, Any]] = field(default_factory=list)
    exact_count: int = 0

    def collect(self, job: JobPosting, *, attempt_index: int) -> bool:
        # Only definite unique hits count toward the page limit. Keep ambiguous hits for semantic review.
        identity = identity_keys(job, self.plan.location)
        if self.identities & identity:
            reason = "duplicate"
        elif conflicts(job, self.scope):
            reason = "scope conflict"
        else:
            match = best_title(job.title, self.plan.titles)
            if match or any(words(job.title) & words(name) for name in self.plan.titles) or job.description:
                self.identities.update(identity)
                self.candidates.append({"job": job.model_dump(), "match": match, "attempt": attempt_index})
                if match:
                    self.exact_count += 1
                return bool(match)
            reason = "unrelated"
        self.exclusions[reason] = self.exclusions.get(reason, 0) + 1
        return False


def execute_query(
    tool: BaseTool,
    *,
    plan: SearchPlan,
    title: str,
    days: int,
    source: str,
    attempt_index: int,
    seen: set[str],
) -> tuple[SearchAttempt, AdzunaError | None]:
    call = {
        "stage": "tool_call", "call_id": attempt_index + 1, "title": title,
        "location": plan.location, "days": days, "query_source": source,
    }
    emit_progress({
        **call, "status": "started", "message": f"Searching Adzuna for “{title}” ({days}d)…",
    })
    fetched = 0
    try:
        results = tool.invoke({"title": title})
        fetched = len(results.postings)
        seen.update(results.postings)
        error = results.error
        total = results.api_total_count
    except AdzunaError as exc:
        error = exc
        total = None
    emit_progress({
        **call, "status": "failed" if error else "done",
        "fetched": fetched, "api_total_count": total, "error": str(error) if error else None,
        "message": f"Adzuna search failed for “{title}”" if error else f"Finished searching for “{title}”",
    })
    attempt = SearchAttempt(
        title_query=title, lookback_days=days, query_source=source,
        new_relevant_postings=0, api_total_count=total, error=str(error) if error else None,
    )
    return attempt, error

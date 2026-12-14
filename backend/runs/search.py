from functools import partial
from typing import Any, Literal

from langgraph.types import Send

from backend.adzuna import make_adzuna_tool
from backend.brief import JobPosting
from backend.model.search import plan_broadening
from backend.model.skill_extraction import analysis_batches
from backend.relevance import classify_ambiguous, identity_keys, words
from backend.runs.schemas import SearchPlan
from backend.runs.search_queries import CandidateScreen, execute_query
from backend.runs.state import RunState
from backend.runs.support import emit_progress, llm_failure, LOOKBACK_WINDOWS
from backend.runs.search_tools import choose_search_title


MAX_AMBIGUOUS_PER_WINDOW = 30


def search_adzuna(state: RunState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    if plan.country is None:
        raise ValueError("An Adzuna search requires a country")
    attempts = list(state.get("search_attempts", []))
    notices = list(state["notices"])
    days = LOOKBACK_WINDOWS[state["expansion_count"]]
    titles = list(plan.titles)
    seen = set(state["seen_ids"])
    screen = CandidateScreen(
        plan=plan,
        scope=state["search_plan"],
        exclusions=dict(state["exclusions"]),
        identities={
            key
            for raw in state["postings"]
            for key in identity_keys(JobPosting.model_validate(raw), plan.location)
        },
    )
    remaining = plan.target_postings - len(state["postings"])
    error = None

    def on_page(info: dict[str, Any]) -> None:
        emit_progress({
            "stage": "fetching_page",
            "title": info["title"],
            "days": info["lookback_days"],
            "page": info["page"],
            "max_pages": info["max_pages"],
            "api_total_count": info["api_total_count"],
            "matched_so_far": len(state["postings"]) + screen.exact_count,
            "target": plan.target_postings,
            "sample_jobs": info["sample_jobs"],
            "message": f"Fetching “{info['title']}” ({info['lookback_days']}d) — page {info['page']}/{info['max_pages']}",
        })

    def on_retry(info: dict[str, Any]) -> None:
        emit_progress({
            "stage": "retrying_adzuna",
            "days": days,
            "page": info["page"],
            "attempt": info["attempt"],
            "max_attempts": info["max_attempts"],
            "message": f"{info['reason']} on page {info['page']}; retrying ({info['attempt']}/{info['max_attempts']})…",
        })

    for index in range(len(titles)):
        tool = make_adzuna_tool(
            plan.country, plan.location, days, remaining - screen.exact_count, seen,
            partial(screen.collect, attempt_index=len(attempts)),
            on_page=on_page, on_retry=on_retry,
        )
        source = "planned"
        if index == 0:
            emit_progress({
                "stage": "selecting_title",
                "days": days,
                "titles": titles.copy(),
                "message": f"Choosing opening title for {days}-day search…",
            })
            selected = choose_search_title(tool, {
                "approved_titles": titles.copy(), "location": plan.location, "country": plan.country,
                "days": days, "previous_yields": attempts.copy(), "remaining": remaining,
            })
            if selected not in titles:
                return {
                    "llm_error": llm_failure("search tool selection"),
                    "search_attempts": attempts,
                    "candidates": screen.candidates,
                    "seen_ids": sorted(seen),
                    "notices": notices,
                    "exclusions": screen.exclusions,
                }
            titles.remove(selected)
            titles.insert(0, selected)
            source = "model"
        title = titles[index]
        attempt, error = execute_query(
            tool, plan=plan, title=title, days=days, source=source,
            attempt_index=len(attempts), seen=seen,
        )
        attempts.append(attempt.model_dump())
        if error or screen.exact_count >= remaining:
            break
    return {
        "search_attempts": attempts, "candidates": screen.candidates, "seen_ids": sorted(seen),
        "notices": notices, "exclusions": screen.exclusions,
        "search_error": (error.status_code, str(error)) if error else None,
    }


def evaluate_relevance(state: RunState) -> dict:
    if state.get("llm_error"):
        return {}
    plan = state["search_plan"]
    postings = list(state["postings"])
    attempts = [dict(item) for item in state["search_attempts"]]
    matches = dict(state["title_matches"])
    excluded = dict(state["exclusions"])
    ambiguous = [JobPosting.model_validate(item["job"]) for item in state["candidates"] if not item["match"]]
    emit_progress({
        "stage": "evaluating_relevance",
        "candidates": len(state["candidates"]),
        "ambiguous": len(ambiguous),
        "exact": len(state["candidates"]) - len(ambiguous),
        "message": f"Reviewing {len(state['candidates'])} candidate(s) ({len(ambiguous)} ambiguous)…",
    })
    # Keep model work bounded even if the API returns hundreds of noisy results.
    if len(ambiguous) > MAX_AMBIGUOUS_PER_WINDOW:
        scope = set().union(*(words(title) for title in plan["titles"]))
        ambiguous.sort(key=lambda job: (-len(words(job.title) & scope), job.source_id))
        reason = "outside semantic review limit"
        excluded[reason] = excluded.get(reason, 0) + len(ambiguous) - MAX_AMBIGUOUS_PER_WINDOW
        ambiguous = ambiguous[:MAX_AMBIGUOUS_PER_WINDOW]
    decisions, unavailable = classify_ambiguous(ambiguous, plan)
    if unavailable:
        return {"llm_error": llm_failure("posting relevance evaluation"), "candidates": []}
    rejected = len(ambiguous) - len(decisions)
    if rejected:
        excluded["unrelated"] = excluded.get("unrelated", 0) + rejected
    for item in state["candidates"]:
        job = item["job"]
        match = item["match"] or decisions.get(job["source_id"])
        if match:
            matches[job["source_id"]] = match
            postings.append(job)
            attempts[item["attempt"]]["new_relevant_postings"] += 1
            if len(postings) >= plan["target_postings"]:
                break
    return {
        "postings": postings, "title_matches": matches, "candidates": [], "exclusions": excluded,
        "search_attempts": attempts, "search_error": None if postings else state.get("search_error"),
    }


def broaden_search(state: RunState) -> dict:
    current_index = state["expansion_count"]
    next_index = current_index + 1
    plan = SearchPlan.model_validate(state["search_plan"])
    next_days = LOOKBACK_WINDOWS[next_index]
    notes = list(state.get("broadening_notes", []))
    updated_titles = list(plan.titles)
    new_titles: list[str] = []

    decision = plan_broadening({
        "titles": updated_titles,
        "location": plan.location,
        "country": plan.country,
        "seniority": plan.seniority,
        "next_lookback_days": next_days,
        "posting_count": len(state.get("postings", [])),
        "target_postings": plan.target_postings,
        "previous_yields": state.get("search_attempts", []),
    })
    if decision is None:
        return {"llm_error": llm_failure("search broadening")}
    existing = {title.casefold() for title in updated_titles}
    for candidate in decision.added_titles:
        if len(updated_titles) >= 5:
            break
        if candidate and any(ch.isalnum() for ch in candidate) and candidate.casefold() not in existing:
            updated_titles.append(candidate)
            new_titles.append(candidate)
            existing.add(candidate.casefold())
    if new_titles:
        notes.append(
            f"Retry {next_index} (widened to {next_days}d): Added {', '.join(new_titles)}"
        )
    else:
        notes.append(f"Retry {next_index} (widened to {next_days}d): Kept existing titles")

    added_note = f" (added {', '.join(new_titles)})" if new_titles else ""
    emit_progress({
        "stage": "broadening",
        "from_days": LOOKBACK_WINDOWS[current_index],
        "to_days": next_days,
        "postings_so_far": len(state.get("postings", [])),
        "target": plan.target_postings,
        "added_titles": new_titles,
        "message": (
            f"Widening search window from {LOOKBACK_WINDOWS[current_index]}d "
            f"to {next_days}d{added_note}…"
        ),
    })
    updated_plan = plan.model_copy(update={"titles": updated_titles}).model_dump()
    return {
        "expansion_count": next_index,
        "search_plan": updated_plan,
        "broadening_notes": notes,
    }


def route_search(state: RunState) -> list[Send] | str:
    if state.get("llm_error"):
        return "review_plan"
    plan = state["search_plan"]
    index = state["expansion_count"]
    if (
        not state["search_attempts"][-1]["error"]
        and len(state["postings"]) < plan["target_postings"]
        and index + 1 < len(LOOKBACK_WINDOWS)
        and LOOKBACK_WINDOWS[index + 1] <= plan["max_days"]
    ):
        return "broaden_search"
    return dispatch_batches(state)


def dispatch_batches(state: RunState) -> list[Send] | Literal["aggregate_metrics", "review_plan"]:
    if state.get("llm_error") or state.get("search_error"):
        return "review_plan"
    if not state["postings"]:
        return "aggregate_metrics"
    batches = list(analysis_batches(state["postings"], 40))
    total_batches = len(batches)
    return [
        Send("analyze_batch", {
            "postings": list(batch),
            "source": state["source"],
            "batch_index": index + 1,
            "total_batches": total_batches,
        })
        for index, batch in enumerate(batches)
    ]

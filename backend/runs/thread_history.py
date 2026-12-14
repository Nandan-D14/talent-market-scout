from datetime import UTC, datetime

from backend.runs import graph as run_graph
from backend.runs.schemas import RunResponse, ThreadSummary


def _threads_namespace(user_id: str) -> tuple[str, str]:
    return ("threads", user_id)


def _derive_thread_title(response: RunResponse) -> str:
    if response.artifacts:
        return response.artifacts[-1].title
    if response.search_plan:
        return f"{response.search_plan.title_query} — {response.search_plan.location}"
    for turn in response.history:
        if turn.sender == "user" and turn.text.strip():
            text = " ".join(turn.text.split())
            return text[:60] + ("…" if len(text) > 60 else "")
    return "Market research"


def record_thread_summary(user_id: str, response: RunResponse) -> None:
    summary = ThreadSummary(
        thread_id=response.thread_id,
        title=_derive_thread_title(response),
        status=response.status,
        source=response.source,
        artifact_count=len(response.artifacts),
        updated_at=datetime.now(UTC).isoformat(),
    )
    run_graph.active_store.put(_threads_namespace(user_id), response.thread_id, summary.model_dump())


def list_thread_summaries(user_id: str, limit: int = 25) -> list[ThreadSummary]:
    items = run_graph.active_store.search(_threads_namespace(user_id), limit=limit)
    summaries: list[ThreadSummary] = []
    for item in items:
        if isinstance(item.value, dict):
            try:
                summaries.append(ThreadSummary.model_validate(item.value))
            except ValueError:
                continue
    summaries.sort(key=lambda item: item.updated_at, reverse=True)
    return summaries[:limit]

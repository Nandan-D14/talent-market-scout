import json
import logging
from collections.abc import Iterator
from queue import Queue
from threading import Thread

from fastapi import HTTPException
from langgraph.types import Command

from backend.model.client import LLMFailedError
from backend.model.config import ModelSettings, use_model_override
from backend.runs import graph as run_graph
from backend.runs.execution import approval_snapshot, approval_updates, execution_config, finish_run, resume_lock
from backend.runs.schemas import Approval


logger = logging.getLogger("backend.runs.api")


def _sse_frame(event: str, payload: str) -> str:
    return f"event: {event}\ndata: {payload}\n\n"


def approval_frames(thread_id: str, plan: Approval, llm_override: ModelSettings | None) -> Iterator[str]:
    config = execution_config(thread_id)
    # Check before sending the headers, then check again under the resume lock.
    approval_snapshot(config)
    return _stream_approval(thread_id, plan, llm_override)


def _stream_approval(thread_id: str, plan: Approval, llm_override: ModelSettings | None) -> Iterator[str]:
    # Keep the resume lock and request ContextVar on one worker thread across SSE yields.
    config = execution_config(thread_id)
    frames: Queue[str | None] = Queue()

    def location_check() -> None:
        frames.put(_sse_frame("progress", json.dumps({
            "stage": "checking_location", "message": "Checking the edited location…",
        })))

    def worker() -> None:
        try:
            with resume_lock(thread_id), use_model_override(llm_override):
                snapshot = approval_snapshot(config)
                updates = approval_updates(plan, snapshot.values["search_plan"], location_check)
                for mode, chunk in run_graph.workflow.stream(
                    Command(resume=updates), config, stream_mode=["custom", "values"],
                ):
                    if mode == "custom" and isinstance(chunk, dict):
                        frames.put(_sse_frame("progress", json.dumps(chunk)))
                response = finish_run(thread_id, run_graph.workflow.get_state(config).values)
                frames.put(_sse_frame("done", response.model_dump_json()))
        except HTTPException as exc:
            frames.put(_sse_frame("error", json.dumps({"status_code": exc.status_code, "detail": exc.detail})))
        except LLMFailedError as exc:
            frames.put(_sse_frame("error", json.dumps({"status_code": 502, "detail": str(exc)})))
        except Exception as exc:
            logger.exception("Streaming approval failed for thread %s", thread_id)
            frames.put(_sse_frame("error", json.dumps({
                "status_code": 500, "detail": str(exc) or "Search failed unexpectedly.",
            })))
        finally:
            frames.put(None)

    Thread(target=worker, daemon=True).start()
    while (frame := frames.get()) is not None:
        yield frame

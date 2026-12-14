from typing import Any

from langgraph.types import interrupt

from backend.brief import MarketBrief
from backend.followup.answer import answer_followup
from backend.followup.routing import classify_followup, extract_window_override
from backend.runs.state import RunState
from backend.runs.support import llm_failure


def _find_artifact(artifacts: list[dict[str, Any]], artifact_id: str | None) -> dict[str, Any] | None:
    if not artifacts:
        return None
    if artifact_id:
        for item in artifacts:
            if item.get("id") == artifact_id:
                return item
        return None
    return artifacts[-1]


def await_followup(state: RunState) -> dict:
    payload = interrupt({
        "status": "completed",
        "active_artifact_id": state.get("active_artifact_id"),
    })
    rollback = {
        "history": list(state.get("history", [])),
        "followup_requests": dict(state.get("followup_requests", {})),
    }
    message = str(payload["message"]).strip()
    requests = dict(rollback["followup_requests"])
    if payload.get("request_id"):
        requests[payload["request_id"]] = payload
    requested_artifact_id = payload.get("active_artifact_id") or state.get("active_artifact_id")
    artifacts = state.get("artifacts", [])
    resolved = _find_artifact(artifacts, requested_artifact_id)
    active_id = resolved["id"] if resolved else state.get("active_artifact_id")
    history = list(rollback["history"])
    history.append({"sender": "user", "text": message})
    return {
        "followup_requests": requests,
        "followup_rollback": rollback,
        "followup_message": message,
        "active_artifact_id": active_id,
        "history": history,
        "llm_error": None,
        "search_error": None,
    }


def handle_followup(state: RunState) -> dict:
    message = state["followup_message"]
    artifacts = list(state.get("artifacts", []))
    active_artifact = _find_artifact(artifacts, state.get("active_artifact_id"))
    rollback = state.get("followup_rollback") or {
        "history": list(state.get("history", []))[:-1],
        "followup_requests": dict(state.get("followup_requests", {})),
    }

    if active_artifact is None:
        return {
            "followup_action": "refine_search",
            "chat": True,
            "message": message,
            "phase": "clarification",
            "questions": [],
            "clarification_log": [],
            "notices": [],
            "applied_preferences": [],
            "search_attempts": [],
            "broadening_notes": [],
            "llm_error": None,
            "search_error": None,
            "postings": [],
            "batch_extractions": None,
            "window_override": extract_window_override(message),
        }

    active_brief = MarketBrief.model_validate(active_artifact["brief"])
    decision = classify_followup(message, active_brief, artifacts, live=True)
    if decision is None:
        return _failed_followup(rollback, "follow-up routing")

    if decision.action == "clarify":
        history = [*state.get("history", []), {
            "sender": "assistant",
            "text": "Do you want to ask about this brief or run a new search? Include the change or question.",
        }]
        return {
            "phase": "completed",
            "history": history,
            "followup_action": "qa",
            "followup_rollback": None,
            "llm_error": None,
        }

    if decision.action == "qa":
        return _answer_question(state, active_artifact, artifacts, rollback)
    return _refine_search(message, active_artifact, active_brief, reset_request=decision.reset_request)


def _failed_followup(rollback: dict, stage: str) -> dict:
    return {
        "followup_action": "qa",
        "phase": "completed",
        "history": rollback["history"],
        "followup_requests": rollback["followup_requests"],
        "followup_rollback": None,
        "llm_error": llm_failure(stage),
    }


def _answer_question(state: RunState, active_artifact: dict, artifacts: list[dict], rollback: dict) -> dict:
    message = state["followup_message"]
    answer = answer_followup(message, active_artifact, artifacts, live=True)
    if answer is None:
        return _failed_followup(rollback, "follow-up answer")
    history = list(state.get("history", []))
    history.append({"sender": "assistant", "text": answer})
    return {
        "followup_action": "qa",
        "phase": "completed",
        "history": history,
        "notices": list(state.get("notices", [])),
        "followup_rollback": None,
        "llm_error": None,
    }


def _refine_search(message: str, active_artifact: dict, active_brief: MarketBrief, *, reset_request: bool) -> dict:
    prior_request = {}
    window = extract_window_override(message)
    if not reset_request:
        # Each branch inherits its own approved edits, including a changed city or title.
        approved = active_artifact.get("approved_plan") or {}
        prior_request = {
            key: value for key, value in {
                "role": active_brief.role,
                "location": active_brief.location,
                "seniority": active_brief.seniority,
                "work_arrangement": active_brief.work_arrangement,
                "preferred_currency": active_brief.preferred_currency,
                "country": approved.get("country"),
                "variants": approved.get("titles", [])[1:],
                "whole_region": (active_artifact.get("original_request") or {}).get("whole_region", False),
            }.items() if value is not None
        }
        window = window or approved.get("max_days")

    return {
        "followup_action": "refine_search",
        "phase": "clarification",
        "chat": True,
        "message": message,
        "request": prior_request,
        "clarification_rounds": 0,
        "questions": [],
        "clarification_log": [],
        "notices": [],
        "applied_preferences": [],
        "search_attempts": [],
        "broadening_notes": [],
        "search_error": None,
        "postings": [],
        "batch_extractions": None,
        "window_override": window,
    }

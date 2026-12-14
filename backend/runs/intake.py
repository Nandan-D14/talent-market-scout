from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from backend.intake import assess_intent, Intent, interpret
from backend.model.client import LLMFailedError
from backend.model.search import plan_search_llm
from backend.runs.schemas import Approval, SearchPlan
from backend.runs.preferences import load_user_preferences, save_user_preferences
from backend.runs.state import RunState
from backend.runs.support import llm_failure, LOOKBACK_WINDOWS


def assess_scope(state: RunState) -> dict:
    previous = state["request"]
    pending = state.get("questions", [])
    notices = list(state.get("notices", []))
    history = list(state.get("history", []))
    if state["chat"]:
        message = state["message"]
        intent = interpret({"previous": previous, "pending": pending, "message": message})
    else:
        structured_parts = [
            f"{key}: {value}"
            for key, value in previous.items()
            if value is not None and key != "variants"
        ]
        intent = interpret({"previous": previous, "pending": pending, "message": "; ".join(structured_parts)})

    if intent is None:
        if pending and state.get("clarify_rollback"):
            rollback = state["clarify_rollback"]
            return {
                "history": rollback["history"],
                "clarification_log": rollback["clarification_log"],
                "clarification_rounds": rollback["clarification_rounds"],
                "request": rollback["request"],
                "clarify_rollback": None,
                "questions": pending,
                "phase": "clarification",
                "llm_error": llm_failure("request interpretation"),
            }
        if state.get("artifacts") and state.get("followup_rollback"):
            rollback = state["followup_rollback"]
            return {
                "history": rollback["history"],
                "followup_requests": rollback["followup_requests"],
                "followup_rollback": None,
                "phase": "completed",
                "llm_error": llm_failure("search refinement"),
            }
        raise LLMFailedError(llm_failure("request interpretation")[1])

    questions = assess_intent(intent, live=True)
    for question in questions:
        question["prompt"] = question["prompt"][:200]
    if questions and state.get("clarification_rounds", 0) >= 3:
        examples = {
            "role": "Enter a specific title, e.g. Civil Engineer or Software Engineer.",
            "location": "Enter a city, or specify the whole region, e.g. all of Texas.",
            "country": "Enter the country code, e.g. US, GB or IN.",
        }
        for question in questions:
            question["prompt"] = examples[question["field"]]
            question["choices"] = {
                "role": ["Civil Engineer", "Software Engineer", "Data Analyst"],
                "location": [f"all of {intent.location}"] if intent.location and len(intent.location) <= 193 else [],
                "country": ["US", "GB", "IN"],
            }[question["field"]]
    if questions:
        prompt_text = " ".join(item["prompt"] for item in questions)
        history.append({"sender": "assistant", "text": prompt_text})
        return {
            "phase": "clarification",
            "request": intent.model_dump(exclude={"questions"}, exclude_none=True),
            "questions": questions,
            "notices": notices,
            "history": history,
            "llm_error": None,
            "clarify_rollback": None,
            "followup_rollback": None,
        }
    return {
        "phase": "approval",
        "request": intent.model_dump(exclude={"questions"}, exclude_none=True),
        "questions": [],
        "notices": notices,
        "history": history,
        "llm_error": None,
    }


def clarify(state: RunState) -> dict:
    pending = state["questions"]
    answers = interrupt(pending)
    rollback = {
        "history": list(state.get("history", [])),
        "clarification_log": list(state.get("clarification_log", [])),
        "clarification_rounds": state.get("clarification_rounds", 0),
        "request": dict(state.get("request", {})),
        "questions": list(pending),
    }
    rounds = rollback["clarification_rounds"] + 1
    log = list(rollback["clarification_log"])
    history = list(rollback["history"])
    if "message" in answers:
        reply = answers["message"]
        for question in pending:
            log.append({"field": question["field"], "question": question["prompt"], "answer": reply})
        history.append({"sender": "user", "text": reply})
        return {
            "chat": True,
            "clarification_rounds": rounds,
            "message": reply,
            "clarification_log": log,
            "history": history,
            "clarify_rollback": rollback,
            "llm_error": None,
            "search_error": None,
        }

    answer_parts: list[str] = []
    for question in pending:
        field = question["field"]
        if field in answers and answers[field] is not None:
            log.append({"field": field, "question": question["prompt"], "answer": str(answers[field])})
            answer_parts.append(str(answers[field]))
    if answer_parts:
        history.append({"sender": "user", "text": ", ".join(answer_parts)})
    return {
        "clarification_rounds": rounds,
        "request": state["request"] | answers,
        "clarification_log": log,
        "history": history,
        "clarify_rollback": rollback,
        "llm_error": None,
        "search_error": None,
    }


def plan_search(state: RunState, *, store: BaseStore) -> dict:
    intent = Intent.model_validate(state["request"])
    user_id = state.get("user_id", "default")
    saved = load_user_preferences(store, user_id)
    applied_preferences: list[str] = []

    preferred_currency = intent.preferred_currency
    if preferred_currency is None and saved.preferred_currency:
        preferred_currency = saved.preferred_currency
        applied_preferences.append(
            f"Applied remembered preferred currency ({preferred_currency}) from cross-run preferences."
        )

    work_arrangement = intent.work_arrangement
    if not work_arrangement and saved.work_arrangement:
        work_arrangement = saved.work_arrangement
        applied_preferences.append(f"Applied remembered work arrangement ({work_arrangement}).")

    raw_override = state.get("window_override")
    window_override = raw_override if raw_override in LOOKBACK_WINDOWS else None
    remembered_max_days = saved.max_days if saved.max_days in LOOKBACK_WINDOWS else None
    if window_override is None and remembered_max_days is not None:
        applied_preferences.append(
            f"Applied remembered maximum search window ({remembered_max_days} days) from cross-run preferences."
        )

    draft = plan_search_llm({
        "source": state["source"],
        "role": intent.role,
        "location": intent.location,
        "country": intent.country,
        "seniority": intent.seniority,
        "work_arrangement": work_arrangement,
        "preferred_currency": preferred_currency,
        "candidate_variants": intent.variants,
        "remembered_max_days": remembered_max_days,
        "window_override": window_override,
    })
    if draft is None:
        if state.get("clarify_rollback"):
            rollback = state["clarify_rollback"]
            return {
                "history": rollback["history"],
                "clarification_log": rollback["clarification_log"],
                "clarification_rounds": rollback["clarification_rounds"],
                "request": rollback["request"],
                "questions": rollback.get("questions", state.get("questions", [])),
                "clarify_rollback": None,
                "followup_rollback": None,
                "phase": "clarification",
                "llm_error": llm_failure("search planning"),
            }
        if state.get("artifacts") and state.get("followup_rollback"):
            rollback = state["followup_rollback"]
            return {
                "history": rollback["history"],
                "followup_requests": rollback["followup_requests"],
                "clarify_rollback": None,
                "followup_rollback": None,
                "phase": "completed",
                "llm_error": llm_failure("search planning"),
            }
        raise LLMFailedError(llm_failure("search planning")[1])

    plan = SearchPlan(
        title_query=draft.titles[0],
        titles=draft.titles,
        location=intent.location,
        country=intent.country,
        seniority=intent.seniority,
        work_arrangement=work_arrangement,
        preferred_currency=preferred_currency,
        max_days=draft.max_days,
        rationale=draft.rationale,
    )
    return {
        "phase": "approval",
        "search_plan": plan.model_dump(),
        "proposed_search": plan.model_dump(),
        "approved_search": None,
        "applied_preferences": applied_preferences,
        "window_override": None,
        "batch_extractions": None,
        "draft_brief": None,
        "llm_error": None,
        "search_error": None,
        "clarify_rollback": None,
        "followup_rollback": None,
    }


def review_plan(state: RunState, *, store: BaseStore) -> dict:
    approved = Approval.model_validate(interrupt(state["search_plan"]))
    user_id = state.get("user_id", "default")
    save_user_preferences(
        store,
        user_id,
        preferred_currency=approved.preferred_currency,
        work_arrangement=approved.work_arrangement,
        max_days=approved.max_days,
    )
    plan = SearchPlan(
        title_query=approved.titles[0],
        rationale=state["search_plan"].get("rationale"),
        **approved.model_dump(),
    )
    return {
        "search_plan": plan.model_dump(),
        "approved_search": plan.model_dump(),
        "llm_error": None,
        "search_error": None,
        "batch_extractions": None,
        "draft_brief": None,
        "expansion_count": 0,
        "broadening_notes": [],
        "seen_ids": [],
        "postings": [],
        "search_attempts": [],
        "title_matches": {},
        "exclusions": {},
    }

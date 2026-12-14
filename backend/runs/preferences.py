import re
from typing import Literal

from langgraph.store.base import BaseStore

from backend.brief import WorkArrangement
from backend.intake import normalize_currency, normalize_work_arrangement
from backend.runs.schemas import UserPreferences


PREFERENCES_KEY = "defaults"
_USER_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def resolve_user_id(raw: str | None) -> str:
    if not raw:
        return "default"
    cleaned = raw.strip()
    return cleaned if _USER_ID_RE.match(cleaned) else "default"


def preferences_namespace(user_id: str) -> tuple[str, str]:
    return ("preferences", user_id)


def load_user_preferences(store: BaseStore, user_id: str) -> UserPreferences:
    item = store.get(preferences_namespace(user_id), PREFERENCES_KEY)
    if not item or not isinstance(item.value, dict):
        return UserPreferences()
    try:
        return UserPreferences.model_validate(item.value)
    except ValueError:
        return UserPreferences()


def save_user_preferences(
    store: BaseStore,
    user_id: str,
    *,
    preferred_currency: str | None = None,
    work_arrangement: WorkArrangement | None = None,
    max_days: Literal[30, 60, 90] | None = None,
) -> None:
    current = load_user_preferences(store, user_id)
    updated = UserPreferences(
        preferred_currency=normalize_currency(preferred_currency) or current.preferred_currency,
        work_arrangement=normalize_work_arrangement(work_arrangement) or current.work_arrangement,
        max_days=max_days if max_days is not None else current.max_days,
    )
    if updated != current:
        store.put(preferences_namespace(user_id), PREFERENCES_KEY, updated.model_dump(exclude_none=True))

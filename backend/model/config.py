import ipaddress
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from os import getenv
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv


load_dotenv()


NEBIUS_DEFAULT_BASE_URL = "https://api.tokenfactory.us-north1.nebius.com/v1"


@dataclass(frozen=True)
class ModelSettings:
    model: str
    api_key: str
    base_url: str = NEBIUS_DEFAULT_BASE_URL


_REQUEST_MODEL_SETTINGS: ContextVar[ModelSettings | None] = ContextVar(
    "tms_request_model_settings",
    default=None,
)


def _default_model_name() -> str:
    return getenv("NEBIUS_MODEL", "").strip() or "zai-org/GLM-5.3-Flash"


def _default_base_url() -> str:
    return (getenv("NEBIUS_BASE_URL", "").strip() or NEBIUS_DEFAULT_BASE_URL).rstrip("/")


def validate_base_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    parsed = urlparse(cleaned)
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Custom LLM base URL must be a public https:// URL.") from exc
    hostname = (parsed.hostname or "").rstrip(".").casefold()
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or hostname == "localhost"
        or hostname.endswith((".local", ".localhost", ".internal"))
    ):
        raise ValueError("Custom LLM base URL must be a public https:// URL.")
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None
    if ip is not None:
        target_ip = getattr(ip, "ipv4_mapped", None) or ip
        if not target_ip.is_global or target_ip.is_multicast or target_ip.is_reserved:
            raise ValueError("Custom LLM base URL must be a public https:// URL.")
    return cleaned


def server_llm_info() -> dict[str, Any]:
    return {
        "llm_configured": bool(getenv("NEBIUS_API_KEY", "").strip()),
        "default_model": _default_model_name(),
        "default_base_url": _default_base_url(),
    }


def build_model_override(
    api_key: str | None,
    *,
    model: str | None = None,
    base_url: str | None = None,
) -> ModelSettings | None:
    key = (api_key or "").strip()
    if not key:
        return None
    raw_url = (base_url or "").strip()
    resolved_url = validate_base_url(raw_url) if raw_url else _default_base_url()
    resolved_model = (model or "").strip() or _default_model_name()
    return ModelSettings(model=resolved_model, api_key=key, base_url=resolved_url)


@contextmanager
def use_model_override(override: ModelSettings | None) -> Iterator[None]:
    if override is None:
        yield
        return
    token = _REQUEST_MODEL_SETTINGS.set(override)
    try:
        yield
    finally:
        _REQUEST_MODEL_SETTINGS.reset(token)


def model_settings() -> ModelSettings | None:
    override = _REQUEST_MODEL_SETTINGS.get()
    if override is not None:
        return override
    api_key = getenv("NEBIUS_API_KEY", "").strip()
    if not api_key:
        return None
    return ModelSettings(model=_default_model_name(), api_key=api_key, base_url=_default_base_url())


def supports_reasoning_effort(settings: ModelSettings) -> bool:
    return (
        "nebius.com" in settings.base_url.lower()
        or settings.model.lower().startswith(("zai-org/glm", "openai/o", "o1", "o3", "o4"))
    )

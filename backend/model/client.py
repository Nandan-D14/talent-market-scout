import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any

import httpx
from openai import APIError

from . import config
from .config import ModelSettings, supports_reasoning_effort
from .prompts import SKILL_EXTRACTION_INSTRUCTION


logger = logging.getLogger("backend.model")


MAX_MODEL_ATTEMPTS = 3


class LLMFailedError(RuntimeError):
    """Raised when the LLM fails or is unconfigured on an initial request."""


_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _strip_code_fences(raw: str) -> str:
    return _CODE_FENCE.sub("", raw.strip()).strip()


def with_retry[T](operation: Callable[[ModelSettings], T]) -> T | None:
    settings = config.model_settings()
    if not settings:
        return None
    for attempt in range(MAX_MODEL_ATTEMPTS):
        try:
            return operation(settings)
        except (APIError, httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError) as error:
            detail = str(error).splitlines()[0][:140] if isinstance(error, ValueError) else ""
            logger.warning(
                "Nebius attempt %d/%d failed on %s (%s%s)",
                attempt + 1,
                MAX_MODEL_ATTEMPTS,
                getattr(settings, "model", "unknown"),
                type(error).__name__,
                f": {detail}" if detail else "",
            )
            if (
                isinstance(error, httpx.HTTPStatusError)
                and error.response.status_code == 429
                and attempt + 1 < MAX_MODEL_ATTEMPTS
            ):
                time.sleep(1.0)
    return None


async def request_completion(settings: ModelSettings, payload: dict) -> dict:
    # The provider can send keepalive bytes indefinitely without a read timeout.
    try:
        async with asyncio.timeout(45), httpx.AsyncClient(timeout=35) as client:
            response = await client.post(
                f"{settings.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.api_key}"},
                json=payload,
            )
            response.raise_for_status()
            return response.json()
    except TimeoutError as exc:
        raise httpx.TimeoutException("Model response deadline exceeded") from exc


def complete(settings: ModelSettings, instruction: str, data: dict, *, as_json: bool = False) -> str:
    payload: dict[str, Any] = {
        "model": settings.model,
        "max_tokens": 6144 if instruction == SKILL_EXTRACTION_INSTRUCTION else 4096,
        "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
    }
    if supports_reasoning_effort(settings):
        payload["reasoning_effort"] = "low"
    if as_json:
        payload["response_format"] = {"type": "json_object"}
    response = asyncio.run(request_completion(settings, payload))
    content = response["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Empty completion")
    return content.strip()

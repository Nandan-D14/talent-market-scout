import json
import logging
import re
import time

import httpx
from openai import APIError

from backend.skills import validate_batch_extraction

from . import client, config
from .client import MAX_MODEL_ATTEMPTS
from .prompts import SKILL_EXTRACTION_INSTRUCTION


logger = logging.getLogger("backend.model")


def description_excerpt(text: str) -> str:
    if len(text.encode()) <= 2400:
        return text
    # Keep the opening, qualification sections and tail, including non-Latin scripts.
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    relevant = [line for line in parts if re.search(
        r"\b(skills?|must|experience|qualifications?|requirements?|preferred|knowledge|proficiency)\b", line, re.I
    )]
    sections = [text.encode()[:450], " ".join(relevant).encode()[:1200], text.encode()[-740:]]
    return "\n".join(part.decode(errors="ignore") for part in sections if part)


def analysis_batches(postings: list[dict], max_count: int, *, byte_budget: int = 28000):
    # UTF-8 bytes bound byte-level token counts without a model-specific tokenizer download.
    batch = []
    budget = 0
    for posting in postings:
        row = {**posting, "description": description_excerpt(posting.get("description", ""))}
        size = len(json.dumps([row["source_id"], row["title"][:200], row["description"]], ensure_ascii=False).encode()) + 50
        if batch and (len(batch) >= max_count or budget + size > byte_budget):
            yield batch
            batch, budget = [], 0
        batch.append(row)
        budget += size
    if batch:
        yield batch


def extract_batch_skills(postings: list[dict[str, str]], *, evidence: dict | None = None) -> tuple[dict[str, list[str]] | None, str | None]:
    if not postings:
        return {}, None
    settings = config.model_settings()
    if not settings:
        return None, "No LLM API key is configured. Add your API key and retry."

    batch_items = [
        {
            "id": str(posting["source_id"]),
            "title": str(posting.get("title", ""))[:200],
            "description": description_excerpt(str(posting.get("description", ""))),
        }
        for posting in postings
    ]
    sources = {item["id"]: f"{item['title']}\n{item['description']}" for item in batch_items}
    last_error = "unavailable response"

    for attempt in range(MAX_MODEL_ATTEMPTS):
        payload: dict[str, object] = {"postings": batch_items}
        if attempt > 0:
            payload["validation_feedback"] = (
                f"Previous response failed validation: {last_error}. "
                "Return valid JSON containing every input posting ID exactly once."
            )
        try:
            raw = client.complete(settings, SKILL_EXTRACTION_INSTRUCTION, payload, as_json=True)
            verified = {}
            skills = validate_batch_extraction(
                raw,
                set(sources),
                sources=sources,
                evidence=verified,
                strict_evidence=(attempt < MAX_MODEL_ATTEMPTS - 1),
            )
            if evidence is not None:
                evidence.update(verified)
            return skills, None
        except (APIError, httpx.HTTPError, httpx.InvalidURL) as error:
            last_error = f"provider error ({type(error).__name__})"
            logger.warning(
                "Nebius skill extraction failed on attempt %d/%d (%s): %s",
                attempt + 1,
                MAX_MODEL_ATTEMPTS,
                getattr(settings, "model", "unknown"),
                last_error,
            )
            if (
                isinstance(error, httpx.HTTPStatusError)
                and error.response.status_code == 429
                and attempt + 1 < MAX_MODEL_ATTEMPTS
            ):
                time.sleep(1.0)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            last_error = str(error).splitlines()[0][:360] or "invalid schema"
            logger.warning(
                "Nebius skill extraction validation failed on attempt %d/%d (%s): %s",
                attempt + 1,
                MAX_MODEL_ATTEMPTS,
                getattr(settings, "model", "unknown"),
                last_error,
            )

    return None, f"skill extraction failed after {MAX_MODEL_ATTEMPTS} attempts ({last_error})"

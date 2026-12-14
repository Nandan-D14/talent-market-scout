import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from os import getenv
from typing import Annotated, Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.brief import JobPosting, SalaryPeriod

Country = Literal[
    "gb", "us", "at", "au", "be", "br", "ca", "ch", "de", "es",
    "fr", "in", "it", "mx", "nl", "nz", "pl", "sg", "za",
]
COUNTRY_CURRENCY: dict[str, str] = {
    "at": "EUR",
    "au": "AUD",
    "be": "EUR",
    "br": "BRL",
    "ca": "CAD",
    "ch": "CHF",
    "de": "EUR",
    "es": "EUR",
    "fr": "EUR",
    "gb": "GBP",
    "in": "INR",
    "it": "EUR",
    "mx": "MXN",
    "nl": "EUR",
    "nz": "NZD",
    "pl": "PLN",
    "sg": "SGD",
    "us": "USD",
    "za": "ZAR",
}
PAGE_SIZE = 50
MAX_PAGES = 5
TITLE_TOKEN = re.compile(r"[\w+#]+")

_CURRENCY_SYMBOLS: dict[str, str] = {
    "$": "USD",
    "£": "GBP",
    "€": "EUR",
    "₹": "INR",
}
_PERIOD_ALIASES: dict[str, SalaryPeriod] = {
    "annual": "annual",
    "annually": "annual",
    "year": "annual",
    "yearly": "annual",
    "per_year": "annual",
    "pa": "annual",
    "monthly": "monthly",
    "month": "monthly",
    "per_month": "monthly",
    "weekly": "weekly",
    "week": "weekly",
    "per_week": "weekly",
    "daily": "daily",
    "day": "daily",
    "per_day": "daily",
    "hourly": "hourly",
    "hour": "hourly",
    "per_hour": "hourly",
    "hr": "hourly",
}


class AdzunaError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class AdzunaPosting(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | int | None = None
    title: str | None = ""
    description: str | None = ""
    company: dict[str, Any] | str | None = None
    created: str | None = None
    redirect_url: str | None = None
    salary_min: float | int | str | None = None
    salary_max: float | int | str | None = None
    salary_is_predicted: bool | int | str | None = None
    salary_currency: str | None = None
    salary_period: str | None = None


class SearchPage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    results: list[AdzunaPosting] = Field(default_factory=list)


class SearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


@dataclass
class SearchResults:
    postings: dict[str, JobPosting]
    error: AdzunaError | None = None


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_employer(company: dict[str, Any] | str | None) -> str | None:
    if isinstance(company, dict):
        return _clean_text(company.get("display_name"))
    return _clean_text(company)


def _parse_date(raw: str | None) -> str | None:
    text = _clean_text(raw)
    if not text:
        return None
    try:
        normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        return datetime.fromisoformat(normalized).date().isoformat()
    except ValueError:
        match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
        if not match:
            return None
        try:
            return datetime.strptime(match.group(1), "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None


def _parse_url(raw: str | None) -> str | None:
    text = _clean_text(raw)
    if not text or not text.lower().startswith(("http://", "https://")):
        return None
    return text


def _parse_number(raw: float | int | str | None) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _parse_bool(raw: bool | int | str | None) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return raw == 1
    if isinstance(raw, str):
        return raw.strip().casefold() in {"1", "true", "yes"}
    return False


def _parse_currency(raw: str | None, country: Country, has_salary: bool) -> str | None:
    text = _clean_text(raw)
    if text:
        if text in _CURRENCY_SYMBOLS:
            return _CURRENCY_SYMBOLS[text]
        letters = re.sub(r"[^A-Za-z]", "", text).upper()
        if len(letters) == 3:
            return letters
    return COUNTRY_CURRENCY.get(country) if has_salary else None


def _parse_period(raw: str | None) -> SalaryPeriod | None:
    text = _clean_text(raw)
    if not text:
        return None
    key = re.sub(r"[\s-]+", "_", text.casefold())
    return _PERIOD_ALIASES.get(key)


def to_job_posting(job: AdzunaPosting, country: Country) -> JobPosting | None:
    if job.id is None:
        return None
    source_id = str(job.id).strip()
    if not source_id:
        return None

    salary_min = _parse_number(job.salary_min)
    salary_max = _parse_number(job.salary_max)
    has_salary = salary_min is not None or salary_max is not None

    return JobPosting(
        source_id=source_id,
        title=(job.title or "").strip(),
        employer=_parse_employer(job.company),
        posted_at=_parse_date(job.created),
        description=(job.description or "").strip(),
        source_url=_parse_url(job.redirect_url),
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=_parse_currency(job.salary_currency, country, has_salary),
        salary_period=_parse_period(job.salary_period),
        salary_is_predicted=_parse_bool(job.salary_is_predicted),
    )


def fetch_page(country: Country, page: int, params: dict[str, str | int]) -> SearchPage:
    url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}?{urlencode(params)}"
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=8) as response:
            return SearchPage.model_validate(json.load(response))
    except HTTPError as error:
        if error.code == 429:
            raise AdzunaError(503, "Adzuna rate limit reached") from None
        if error.code in {401, 403}:
            raise AdzunaError(502, "Adzuna rejected the configured credentials or access") from None
        raise AdzunaError(502, f"Adzuna search returned HTTP {error.code}") from None
    except TimeoutError:
        raise AdzunaError(504, "Adzuna search timed out") from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise AdzunaError(504, "Adzuna search timed out") from None
        raise AdzunaError(502, "Could not connect to Adzuna") from None
    except ValueError:
        raise AdzunaError(502, "Adzuna returned an invalid search response") from None


def search_postings(
    country: Country, title: str, location: str, lookback_days: int,
    target: int, seen_ids: set[str],
) -> SearchResults:
    app_id = getenv("ADZUNA_APP_ID", "").strip() or getenv("ADZUNA_ID", "").strip()
    app_key = getenv("ADZUNA_APP_KEY", "").strip() or getenv("ADZUNA_API_KEY", "").strip()
    if not app_id or not app_key:
        raise AdzunaError(503, "Adzuna application ID and key are required for live search")

    params = {
        "app_id": app_id,
        "app_key": app_key,
        "results_per_page": PAGE_SIZE,
        "what": title,
        "where": location,
        "max_days_old": lookback_days,
    }
    query_words = set(TITLE_TOKEN.findall(title.casefold()))
    postings: dict[str, JobPosting] = {}
    for page in range(1, MAX_PAGES + 1):
        try:
            results = fetch_page(country, page, params).results
        except AdzunaError as error:
            return SearchResults(postings, error)
        for job in results:
            posting = to_job_posting(job, country)
            if posting is None or posting.source_id in seen_ids or posting.source_id in postings:
                continue
            title_words = set(TITLE_TOKEN.findall(posting.title.casefold()))
            if not query_words or not query_words <= title_words:
                continue
            postings[posting.source_id] = posting
            if len(postings) >= target:
                return SearchResults(postings)
        if len(results) < PAGE_SIZE:
            break
    return SearchResults(postings)


def make_adzuna_tool(
    country: Country, location: str, lookback_days: int, target: int, seen_ids: set[str],
) -> BaseTool:
    @tool(args_schema=SearchQuery)
    def search_adzuna(title: str) -> SearchResults:
        """Find real Adzuna postings for a job title in the market and date window provided."""
        return search_postings(country, title, location, lookback_days, target, seen_ids)

    return search_adzuna

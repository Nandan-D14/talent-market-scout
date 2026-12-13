import json
import re
from dataclasses import dataclass
from os import getenv
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, ConfigDict, StringConstraints

Country = Literal[
    "gb", "us", "at", "au", "be", "br", "ca", "ch", "de", "es",
    "fr", "in", "it", "mx", "nl", "nz", "pl", "sg", "za",
]
PAGE_SIZE = 50
MAX_PAGES = 5
TITLE_TOKEN = re.compile(r"[\w+#]+")
SKILL_PATTERNS = {
    skill: re.compile(rf"(?<![\w-]){re.escape(skill)}(?![\w-])", re.IGNORECASE)
    for skill in (
        "AutoCAD", "AWS", "Azure", "Docker", "Excel", "Java", "JavaScript",
        "Kubernetes", "Power BI", "Project Management", "Python", "React",
        "Site Planning", "SQL", "Tableau", "TypeScript",
    )
}


class AdzunaError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class AdzunaPosting(BaseModel):
    id: str
    title: str = ""
    description: str = ""


class SearchPage(BaseModel):
    results: list[AdzunaPosting]


class SearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


@dataclass
class SearchResults:
    postings: dict[str, list[str]]
    error: AdzunaError | None = None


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
    postings: dict[str, list[str]] = {}
    for page in range(1, MAX_PAGES + 1):
        try:
            results = fetch_page(country, page, params).results
        except AdzunaError as error:
            return SearchResults(postings, error)
        for job in results:
            if job.id in seen_ids or job.id in postings:
                continue
            title_words = set(TITLE_TOKEN.findall(job.title.casefold()))
            if not query_words or not query_words <= title_words:
                continue
            text = f"{job.title}\n{job.description}"
            postings[job.id] = [skill for skill, pattern in SKILL_PATTERNS.items() if pattern.search(text)]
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

"""Test doubles simulating strict LLM responses without exercising runtime fallbacks."""

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from types import SimpleNamespace
from unittest.mock import patch

from backend.followup import fallback_classify_followup
from backend.intake import (
    Intent, COUNTRIES, REGION, SPLIT, VAGUE, _ARRANGEMENT_RE, _CURRENCY_RE,
    _SENIORITY_RE, country_code, normalize_work_arrangement,
)
from backend.model import (
    BROADENING_INSTRUCTION,
    BRIEF_SYNTHESIS_INSTRUCTION,
    FOLLOWUP_ANSWER_INSTRUCTION,
    FOLLOWUP_CLASSIFY_INSTRUCTION,
    LOCATION_REVIEW_INSTRUCTION,
    SEARCH_PLAN_INSTRUCTION,
    SKILL_EXTRACTION_INSTRUCTION,
    ModelSettings,
)
from backend.skills import extract_keyword_skills, support_for

CITY_ALIASES = {"bengaluru": "Bangalore", "nyc": "New York City", "sf": "San Francisco"}
CITIES = {
    "bangalore": "in", "bengaluru": "in", "mumbai": "in", "delhi": "in", "pune": "in",
    "hyderabad": "in", "chennai": "in", "dallas": "us", "austin": "us", "texas": "us",
    "seattle": "us", "new york city": "us", "san francisco": "us", "boston": "us",
    "london": "gb", "berlin": "de", "toronto": "ca", "sydney": "au", "paris": "fr",
}
_BROAD_REGION_COUNTRIES: dict[str, str] = {
    "texas": "us", "california": "us", "florida": "us", "new york": "us", "illinois": "us",
    "ohio": "us", "georgia": "us", "virginia": "us", "washington": "us", "massachusetts": "us",
    "pennsylvania": "us", "north carolina": "us", "colorado": "us", "arizona": "us",
    "england": "gb", "scotland": "gb", "wales": "gb",
    "ontario": "ca", "karnataka": "in", "maharashtra": "in",
}

def fallback_intent(previous: dict, message: str, pending: list[dict]) -> Intent:
    intent = Intent.model_validate(previous)
    answer = message.strip(" .?!")
    if not answer or answer.casefold() in VAGUE:
        return intent

    arrangement_match = _ARRANGEMENT_RE.search(answer)
    if arrangement_match:
        parsed_arrangement = normalize_work_arrangement(arrangement_match.group(1))
        if parsed_arrangement:
            intent.work_arrangement = parsed_arrangement
    currency_match = _CURRENCY_RE.search(answer)
    if currency_match:
        intent.preferred_currency = currency_match.group(1).upper()
    seniority_match = _SENIORITY_RE.search(answer)
    if seniority_match and not intent.seniority:
        raw_level = seniority_match.group(1).strip()
        intent.seniority = "VP" if raw_level.casefold() == "vp" else raw_level.title()

    field = pending[0]["field"] if pending else None
    if field == "country" and "," not in answer:
        intent.country = country_code(answer) if len(answer) <= 200 else None
        return intent

    cleaned_answer = re.sub(
        r"\b(?:in|using|paid in|prefer(?:red)?(?:\s+currency)?)\s+(?:USD|GBP|EUR|INR|CAD|AUD|SGD|NZD|CHF|BRL|MXN|PLN|ZAR)\b",
        "",
        answer,
        flags=re.I,
    )
    cleaned_answer = re.sub(
        r"(?:\s*[,\(\-]\s*)?(?:fully remote|work from home|wfh|remote|hybrid|on[- ]?site|in[- ]?office)\)?",
        "",
        cleaned_answer,
        flags=re.I,
    )
    cleaned_answer = re.sub(
        r"\b(?:widen|expand|change|switch|set)?\s*(?:the\s+)?(?:search\s+)?(?:window\s+)?(?:to\s+)?(?:last\s+)?(?:30|60|90)\s*[-]?\s*days?\b",
        "",
        cleaned_answer,
        flags=re.I,
    )
    cleaned_answer = re.sub(
        r"^(?:(?:ok|okay|please|can\s+you)\s+)?(?:now\s+)?(?:check(?:\s+out)?|try|compare(?:\s+this)?\s+(?:with|to|against)|"
        r"switch\s+to|change\s+(?:the\s+)?(?:location|city|role|title|market)\s+to|"
        r"what\s+about|how\s+about|scout(?:\s+for)?)\s+(?:an?\s+)?",
        "",
        cleaned_answer.strip(" ,.-"),
        flags=re.I,
    )
    cleaned_answer = re.sub(r"\s+instead$", "", cleaned_answer, flags=re.I)
    cleaned_answer = " ".join(cleaned_answer.split()).strip(" ,.-")
    if not cleaned_answer:
        return intent

    parts = SPLIT.split(cleaned_answer, maxsplit=1)
    role = location = ""
    if field == "country" or (field == "location" and (len(parts) == 1 or "," in cleaned_answer)):
        location = cleaned_answer
    elif len(parts) == 2:
        role, location = parts
    elif (
        cleaned_answer.casefold() in CITIES
        or cleaned_answer.casefold() in CITY_ALIASES
        or cleaned_answer.casefold() in _BROAD_REGION_COUNTRIES
        or cleaned_answer.casefold() in COUNTRIES
        or REGION.match(cleaned_answer)
    ):
        location = cleaned_answer
    else:
        role = cleaned_answer

    if role:
        role = re.sub(
            r"^(?:(?:we|i) (?:need|want|am looking for|are looking for|are hiring)|"
            r"find|search for|research|show me|hiring|looking for)\s+(?:to hire\s+)?(?:an?\s+)?",
            "", role, flags=re.I,
        )
        role = re.sub(r"\s+(?:jobs|postings|roles)$", "", role, flags=re.I).strip()
        if role and len(role) <= 200 and role.casefold() not in VAGUE:
            intent.role = role
            intent.variants = []
            for original, equivalent in (("Developer", "Engineer"), ("Engineer", "Developer")):
                if re.search(rf"\b(?:software|python|java|frontend|backend|web) {original}$", role, re.I):
                    intent.variants = [role[:-len(original)] + equivalent]
    if location:
        place, _, suffix = location.partition(",")
        if place.casefold() in {"statewide", "the entire state", "the whole state"} and intent.location:
            intent.whole_region = True
            return intent
        place = REGION.sub("", place).strip()
        if place and len(place) <= 200 and place.casefold() not in VAGUE:
            intent.whole_region = bool(REGION.match(location) or re.search(r"\b(across|throughout)\b", answer, re.I))
            intent.location = place
            if suffix and len(suffix) <= 200:
                intent.country = country_code(suffix)
            else:
                intent.country = (
                    CITIES.get(place.casefold())
                    or _BROAD_REGION_COUNTRIES.get(place.casefold())
                    or COUNTRIES.get(place.casefold())
                )
    return intent



_IN_FAKE_LLM: ContextVar[bool] = ContextVar("tms_in_fake_llm", default=False)


def _fake_brief_synthesis(user_data: dict) -> dict:
    options = user_data["sentence_options"]
    return {
        "summary_sentences": [{"fact": "scope"}, {"fact": "skills"}],
        **{name: {"fact": next(iter(values))} for name, values in options.items() if name != "summary"},
        "hiring_outlook_label": user_data["allowed_outlooks"][-1],
    }


def _fake_followup_answer(user_data: dict) -> str:
    question = str(user_data.get("question", ""))
    lower = question.casefold()
    active = user_data.get("active_artifact", {})
    others = user_data.get("other_artifacts", [])
    role = active.get("role", "Role")
    location = active.get("location", "Market")
    demand = active.get("demand", {})
    count = demand.get("posting_count", 0)
    employers = [item.get("name") for item in demand.get("top_employers", []) if item.get("name")]
    skills = [item.get("skill") for item in active.get("top_skills", []) if item.get("skill")]

    if len(others) >= 1 and re.search(r"\b(compare|comparison|vs\.?|versus|difference)\b", lower):
        parts = [f"v{active.get('version', 1)} ({role} — {location}): {count} postings"]
        for other in others:
            parts.append(
                f"v{other.get('version', 1)} ({other.get('role')} — {other.get('location')}): {other.get('posting_count', 0)} postings"
            )
        return "Comparison: " + "; ".join(parts) + "."

    if "email" in lower or "draft" in lower:
        employer_note = f" Top hiring employer: {employers[0]}." if employers else ""
        return (
            f"Subject: Market Snapshot — {role} in {location}\n\n"
            f"We analyzed {count} postings in {location}.{employer_note}"
        )

    if employers and ("hiring" in lower or "employer" in lower or "company" in lower):
        return f"Top employers for {role} in {location} across {count} postings: {', '.join(employers[:3])}."

    if skills and ("skill" in lower or "tech" in lower or "stack" in lower):
        return f"Top requested skills for {role} in {location}: {', '.join(skills[:5])}."

    return f"Active brief v{active.get('version', 1)} ({role} — {location}) covers {count} postings."


@contextmanager
def mock_llm_pipeline():
    """Patch LLM transport with realistic schema-valid responses for non-failure tests."""
    from backend.brief import MarketBrief

    async def fake_request_completion(settings: ModelSettings, payload: dict) -> dict:
        del settings
        messages = payload["messages"]
        instruction = messages[0]["content"]
        user_data = json.loads(messages[1]["content"])

        if instruction == SKILL_EXTRACTION_INSTRUCTION:
            rows = []
            for posting in user_data["postings"]:
                title = posting.get("title", "")
                desc = posting.get("description", "")
                source = f"{title}\n{desc}"
                skills = []
                for name in extract_keyword_skills(title, desc):
                    ev = support_for(name, source)
                    skills.append({"name": name, "priority": "required", "excerpt": ev.excerpt})
                rows.append({"id": posting["id"], "skills": skills})
            content = json.dumps({"postings": rows})
        elif instruction == BRIEF_SYNTHESIS_INSTRUCTION:
            content = json.dumps(_fake_brief_synthesis(user_data))
        elif instruction == LOCATION_REVIEW_INSTRUCTION:
            content = json.dumps({"status": "valid", "canonical_location": user_data["location"]})
        elif instruction == BROADENING_INSTRUCTION:
            content = json.dumps({
                "added_titles": [],
                "rationale": f"Widened search window to {user_data['next_lookback_days']} days to expand recall.",
            })
        elif instruction == SEARCH_PLAN_INSTRUCTION:
            role = user_data.get("role") or ""
            seniority = user_data.get("seniority") or ""
            variants = list(user_data.get("candidate_variants") or [])
            candidates: list[str] = []
            if (
                user_data.get("source") == "adzuna"
                and seniority
                and role
                and seniority.casefold() not in role.casefold()
            ):
                candidates.append(f"{seniority} {role}")
            if role:
                candidates.append(role)
            candidates.extend(variants)
            titles: list[str] = []
            for title in candidates:
                if title and title.casefold() not in {item.casefold() for item in titles}:
                    titles.append(title)
                if len(titles) == 5:
                    break
            max_days = user_data.get("window_override") or user_data.get("remembered_max_days") or 90
            content = json.dumps({
                "titles": titles,
                "max_days": max_days,
                "rationale": f"Search {user_data.get('location', 'the target market')} using {len(titles)} title variant(s) up to {max_days} days.",
            })
        elif instruction == FOLLOWUP_CLASSIFY_INSTRUCTION:
            from backend.brief import DemandMetrics, CompensationMetrics, HiringOutlook, Recommendations, RecencyMetrics, RunNotes, SalaryBandRecommendation
            ab = user_data["active_brief"]
            brief_stub = MarketBrief(
                role=ab["role"],
                location=ab["location"],
                seniority=ab.get("seniority"),
                work_arrangement=ab.get("work_arrangement"),
                preferred_currency=ab.get("preferred_currency"),
                source="adzuna",
                posting_count=0,
                posting_shortfall=200,
                skills={},
                summary="stub",
                analysis_window_days=ab.get("analysis_window_days", 30),
                demand=DemandMetrics(
                    posting_count=0, target_postings=200, posting_shortfall=200,
                    source="adzuna", analysis_window_days=30, recency=RecencyMetrics(),
                ),
                compensation=CompensationMetrics(analyzed_postings=0),
                recommendations=Recommendations(
                    recommended_title=ab["role"],
                    title_rationale="stub",
                    skills_rationale="stub",
                    salary_band=SalaryBandRecommendation(available=False, reason="stub"),
                ),
                hiring_outlook=HiringOutlook(label="Competitive", reason="stub"),
                run_notes=RunNotes(search_scope="stub", postings_analyzed=0, skill_extraction_method="none"),
            )
            artifacts_stub = [
                {"id": item["id"], "brief": {"role": ab["role"], "location": item["title"].split(" — ")[-1]}}
                for item in user_data.get("existing_artifacts", [])
            ]
            decision = fallback_classify_followup(user_data["message"], brief_stub, artifacts_stub)
            content = decision.model_dump_json()
        elif instruction == FOLLOWUP_ANSWER_INSTRUCTION:
            content = _fake_followup_answer(user_data)
        elif "plan" in user_data and "postings" in user_data:
            matches = [
                {"id": pid, "title": None, "excerpt": ""}
                for pid in user_data["postings"]
            ]
            content = json.dumps({"matches": matches})
        elif "previous" in user_data and "message" in user_data:
            msg = str(user_data["message"])
            prev = user_data["previous"]
            if isinstance(prev, dict) and ("role: " in msg or "location: " in msg):
                intent = Intent.model_validate({
                    k: v for k, v in prev.items() if k in Intent.model_fields
                })
            else:
                intent = fallback_intent(prev, msg, user_data.get("pending", []))
            if intent.location and intent.location.casefold() in CITY_ALIASES:
                intent.location = CITY_ALIASES[intent.location.casefold()]
            if intent.location and not intent.country:
                intent.country = CITIES.get(intent.location.casefold()) or _BROAD_REGION_COUNTRIES.get(intent.location.casefold())
            if intent.location and intent.location.casefold() in _BROAD_REGION_COUNTRIES and not intent.whole_region:
                from backend.intake import Question
                intent.questions = [q for q in intent.questions if q.field != "location"]
                intent.questions.append(Question(field="location", prompt="Which city or the whole region?"))
            content = intent.model_dump_json()
        else:
            content = json.dumps({"variants": []})

        return {"choices": [{"message": {"content": content}}]}

    class _FakeChat:
        def __init__(self, **_kwargs):
            pass

        def bind_tools(self, tools, **_kwargs):
            tool_name = tools[0].name

            def _invoke(messages):
                context = json.loads(messages[1][1])
                chosen = context["approved_titles"][0]
                return SimpleNamespace(
                    invalid_tool_calls=[],
                    tool_calls=[{"name": tool_name, "args": {"title": chosen}}],
                )

            return SimpleNamespace(invoke=_invoke)

    token = _IN_FAKE_LLM.set(True)
    try:
        with (
            patch.dict("os.environ", {"NEBIUS_API_KEY": "test-nebius-key", "NEBIUS_MODEL": "zai-org/GLM-5.3-Flash"}),
            patch("backend.model.client.request_completion", side_effect=fake_request_completion),
            patch("backend.runs.search_tools.ChatOpenAI", _FakeChat),
        ):
            yield
    finally:
        _IN_FAKE_LLM.reset(token)


def approve_live_plan(client, run: dict, *, headers: dict[str, str] | None = None) -> dict:
    from backend.adzuna import SearchPage

    assert run["status"] == "needs_approval", run
    plan = run["search_plan"]
    approval = {
        key: plan[key]
        for key in ("titles", "location", "country", "max_days", "seniority", "work_arrangement", "preferred_currency")
    }
    page = SearchPage.model_validate({
        "count": 1,
        "results": [{
            "id": "job-1",
            "title": plan["title_query"],
            "description": "Work with SQL and PostgreSQL.",
            "company": {"display_name": "Apex Analytics"},
        }],
    })
    with (
        patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
        patch("backend.adzuna.fetch_page", return_value=page),
    ):
        response = client.post(f"/api/runs/{run['thread_id']}/approve", json=approval, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()

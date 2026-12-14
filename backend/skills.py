"""Skill alias normalization, keyword fallback extraction, and LLM batch validation."""

import re
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SKILL_ALIASES: dict[str, str] = {
    "a/b testing": "A/B Testing",
    "ab testing": "A/B Testing",
    "agile": "Agile",
    "ai": "AI",
    "ai & machine learning": "Machine Learning",
    "ai/ml": "Machine Learning",
    "airflow": "Apache Airflow",
    "amazon web services": "AWS",
    "apache airflow": "Apache Airflow",
    "apache spark": "Apache Spark",
    "arcgis": "GIS",
    "artificial intelligence": "AI",
    "auto cad": "AutoCAD",
    "autocad": "AutoCAD",
    "aws": "AWS",
    "azure": "Azure",
    "bash": "Bash",
    "bi": "Business Intelligence",
    "c#": "C#",
    "c++": "C++",
    "ci cd": "CI/CD",
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "civil 3d": "Civil 3D",
    "civil3d": "Civil 3D",
    "cpp": "C++",
    "csharp": "C#",
    "data analysis": "Data Analytics",
    "data cleaning": "Data Cleaning",
    "data cleansing": "Data Cleaning",
    "data modeling": "Data Modeling",
    "data modelling": "Data Modeling",
    "data visualization": "Data Visualization",
    "data viz": "Data Visualization",
    "data warehouse": "Data Warehousing",
    "data warehouses": "Data Warehousing",
    "data warehousing": "Data Warehousing",
    "database": "Databases",
    "databases": "Databases",
    "dbt": "dbt",
    "django": "Django",
    "docker": "Docker",
    "ecmascript": "JavaScript",
    "elt": "ETL",
    "etl": "ETL",
    "excel": "Excel",
    "fastapi": "FastAPI",
    "figma": "Figma",
    "flask": "Flask",
    "gcp": "GCP",
    "gis": "GIS",
    "git": "Git",
    "github": "GitHub",
    "gitlab": "GitLab",
    "go": "Go",
    "golang": "Go",
    "google cloud": "GCP",
    "google cloud platform": "GCP",
    "graphql": "GraphQL",
    "java": "Java",
    "javascript": "JavaScript",
    "jira": "Jira",
    "js": "JavaScript",
    "k8s": "Kubernetes",
    "kubernetes": "Kubernetes",
    "large language models": "LLMs",
    "linux": "Linux",
    "llm": "LLMs",
    "llms": "LLMs",
    "looker": "Looker",
    "machine learning": "Machine Learning",
    "microsoft azure": "Azure",
    "microsoft excel": "Excel",
    "microsoft power bi": "Power BI",
    "ml": "Machine Learning",
    "ms excel": "Excel",
    "ms power bi": "Power BI",
    "ms sql": "SQL Server",
    "ms sql server": "SQL Server",
    "mssql": "SQL Server",
    "mysql": "MySQL",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "node": "Node.js",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "numpy": "NumPy",
    "pandas": "Pandas",
    "postgres": "PostgreSQL",
    "postgres sql": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "power bi": "Power BI",
    "power query": "Power Query",
    "powerbi": "Power BI",
    "project management": "Project Management",
    "psql": "PostgreSQL",
    "py": "Python",
    "pyspark": "Apache Spark",
    "python": "Python",
    "python 3": "Python",
    "python3": "Python",
    "pytorch": "PyTorch",
    "react": "React",
    "react.js": "React",
    "reactjs": "React",
    "rest": "REST APIs",
    "rest api": "REST APIs",
    "rest apis": "REST APIs",
    "restful": "REST APIs",
    "restful apis": "REST APIs",
    "revit": "Revit",
    "rust": "Rust",
    "salesforce": "Salesforce",
    "scikit-learn": "scikit-learn",
    "scrum": "Scrum",
    "shell scripting": "Bash",
    "site planning": "Site Planning",
    "sklearn": "scikit-learn",
    "snowflake": "Snowflake",
    "spark": "Apache Spark",
    "sql": "SQL",
    "sql server": "SQL Server",
    "statistical analysis": "Statistics",
    "statistics": "Statistics",
    "t-sql": "SQL Server",
    "tableau": "Tableau",
    "tensorflow": "TensorFlow",
    "terraform": "Terraform",
    "ts": "TypeScript",
    "tsql": "SQL Server",
    "typescript": "TypeScript",
    "vue": "Vue.js",
    "vue.js": "Vue.js",
    "vuejs": "Vue.js",
}

# Unambiguous multi-character terms for regex fallback extraction.
_KEYWORD_TERMS: tuple[str, ...] = (
    "A/B Testing",
    "Airflow",
    "Amazon Web Services",
    "Apache Airflow",
    "Apache Spark",
    "ArcGIS",
    "AutoCAD",
    "AWS",
    "Azure",
    "CI/CD",
    "Civil 3D",
    "Data Modeling",
    "Data Visualization",
    "dbt",
    "Django",
    "Docker",
    "ETL",
    "Excel",
    "FastAPI",
    "Figma",
    "GCP",
    "GIS",
    "Google Cloud",
    "GraphQL",
    "Java",
    "JavaScript",
    "Jira",
    "k8s",
    "Kubernetes",
    "Looker",
    "Machine Learning",
    "Microsoft Excel",
    "MS Excel",
    "MySQL",
    "Next.js",
    "Node.js",
    "NumPy",
    "Pandas",
    "Postgres",
    "PostgreSQL",
    "Power BI",
    "PowerBI",
    "Project Management",
    "PySpark",
    "Python",
    "PyTorch",
    "React",
    "React.js",
    "Revit",
    "Salesforce",
    "scikit-learn",
    "Site Planning",
    "Snowflake",
    "SQL",
    "SQL Server",
    "Tableau",
    "TensorFlow",
    "Terraform",
    "TypeScript",
)

KEYWORD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"(?<![\w-]){re.escape(term)}(?![\w-])", re.IGNORECASE), SKILL_ALIASES.get(term.casefold(), term))
    for term in _KEYWORD_TERMS
]

_OUTER_TRIM = " \t\r\n.,;:-•*\"'"
_WRAPPER_PAIRS = (("(", ")"), ("[", "]"), ("{", "}"))
_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _balanced_wrappers(text: str, left: str, right: str) -> bool:
    depth = 0
    for ch in text:
        if ch == left:
            depth += 1
        elif ch == right:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _strip_outer_punctuation(raw: str) -> str:
    cleaned = " ".join(raw.strip(_OUTER_TRIM).split())
    changed = True
    while changed and cleaned:
        changed = False
        for left, right in _WRAPPER_PAIRS:
            if cleaned.startswith(left) and cleaned.endswith(right) and len(cleaned) > 2:
                inner = " ".join(cleaned[1:-1].strip(_OUTER_TRIM).split())
                if inner and _balanced_wrappers(inner, left, right):
                    cleaned = inner
                    changed = True
    return cleaned


class SkillEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    priority: Literal["required", "preferred", "unspecified"] = "unspecified"
    excerpt: str = Field(min_length=1, max_length=200)


class PostingSkillsItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | int
    skills: list[SkillEvidence | str] = Field(max_length=40)


class BatchSkillExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    postings: list[PostingSkillsItem]


def normalize_skill(raw: str) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = _strip_outer_punctuation(raw)
    if not cleaned or len(cleaned) > 60 or not any(ch.isalnum() for ch in cleaned):
        return None
    return SKILL_ALIASES.get(cleaned.casefold(), cleaned)


def dedupe_posting_skills(skills: Iterable[str]) -> list[str]:
    seen: dict[str, str] = {}
    for raw in skills:
        normalized = normalize_skill(raw)
        if not normalized:
            continue
        key = normalized.casefold()
        if key not in seen:
            seen[key] = normalized
    return sorted(seen.values(), key=lambda item: (item.casefold(), item))


def extract_keyword_skills(title: str, description: str) -> list[str]:
    text = f"{title}\n{description}"
    matched = [canonical for pattern, canonical in KEYWORD_PATTERNS if pattern.search(text)]
    return dedupe_posting_skills(matched)


def _norm_ws(text: str) -> str:
    return " ".join(text.split()).casefold()


def support_for(skill: SkillEvidence | str, text: str) -> SkillEvidence:
    name = normalize_skill(skill if isinstance(skill, str) else skill.name)
    if not name:
        raise ValueError("Invalid skill")
    excerpt = text if isinstance(skill, str) else skill.excerpt
    if _norm_ws(excerpt) not in _norm_ws(text):
        raise ValueError("Skill excerpt is missing from posting")
    aliases = [name, *(key for key, value in SKILL_ALIASES.items() if value == name)]
    patterns = []
    for alias in aliases:
        prefix = r"(?<!\w)" if re.match(r"\w", alias) else ""
        suffix = r"(?!\w)" if re.search(r"\w$", alias) else ""
        patterns.append(f"{prefix}{re.escape(alias)}{suffix}")
    match = re.search("|".join(patterns), excerpt, re.I)
    if not match:
        raise ValueError("Skill has no matching evidence")
    if isinstance(skill, str):
        return SkillEvidence(name=name, excerpt=match.group())
    return skill.model_copy(update={"name": name})


def validate_batch_extraction(
    raw_json: str, expected_ids: set[str], *, sources: dict[str, str] | None = None,
    evidence: dict[str, list[dict]] | None = None,
    strict_evidence: bool = True,
) -> dict[str, list[str]]:
    cleaned = _CODE_FENCE.sub("", raw_json.strip()).strip()
    parsed = BatchSkillExtraction.model_validate_json(cleaned)

    seen_ids: set[str] = set()
    duplicates: set[str] = set()
    unknown: set[str] = set()
    evidence_errors: list[str] = []
    result: dict[str, list[str]] = {}

    for item in parsed.postings:
        if isinstance(item.id, bool):
            raise ValueError("Invalid boolean posting ID")
        posting_id = str(item.id).strip()
        if posting_id not in expected_ids:
            unknown.add(posting_id)
            continue
        if posting_id in seen_ids:
            duplicates.add(posting_id)
            continue
        seen_ids.add(posting_id)
        if sources is None:
            result[posting_id] = dedupe_posting_skills(
                skill if isinstance(skill, str) else skill.name for skill in item.skills
            )
            continue
        verified = {}
        for skill in item.skills:
            try:
                claim = support_for(skill, sources[posting_id])
            except ValueError as exc:
                skill_label = skill if isinstance(skill, str) else skill.name
                evidence_errors.append(f"{exc} (posting {posting_id}, skill {skill_label!r})")
                continue
            verified.setdefault(claim.name.casefold(), claim)
        result[posting_id] = dedupe_posting_skills(claim.name for claim in verified.values())
        if evidence is not None:
            evidence[posting_id] = [claim.model_dump() for claim in verified.values()]

    if unknown:
        raise ValueError(f"Unknown posting IDs returned: {', '.join(sorted(unknown)[:5])}")
    if duplicates:
        raise ValueError(f"Duplicate posting IDs returned: {', '.join(sorted(duplicates)[:5])}")
    missing = expected_ids - seen_ids
    if missing:
        raise ValueError(f"Missing posting IDs: {', '.join(sorted(missing)[:5])}")
    if strict_evidence and evidence_errors:
        raise ValueError("; ".join(evidence_errors[:6]))
    return result

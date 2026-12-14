"""Skill alias normalization, keyword fallback extraction, and LLM batch validation."""

import re
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field

SKILL_ALIASES: dict[str, str] = {
    "a/b testing": "A/B Testing",
    "ab testing": "A/B Testing",
    "agile": "Agile",
    "ai": "AI",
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
    "c#": "C#",
    "c++": "C++",
    "ci cd": "CI/CD",
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "civil 3d": "Civil 3D",
    "civil3d": "Civil 3D",
    "cpp": "C++",
    "csharp": "C#",
    "data modeling": "Data Modeling",
    "data modelling": "Data Modeling",
    "data visualization": "Data Visualization",
    "data viz": "Data Visualization",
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

_TRIM_CHARS = " \t\r\n.,;:-•*\"'()[]{}"
_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class PostingSkillsItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | int
    skills: list[str] = Field(default_factory=list, max_length=40)


class BatchSkillExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    postings: list[PostingSkillsItem]


def normalize_skill(raw: str) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.strip(_TRIM_CHARS).split())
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


def validate_batch_extraction(raw_json: str, expected_ids: set[str]) -> dict[str, list[str]]:
    cleaned = _CODE_FENCE.sub("", raw_json.strip()).strip()
    parsed = BatchSkillExtraction.model_validate_json(cleaned)

    seen_ids: set[str] = set()
    duplicates: set[str] = set()
    unknown: set[str] = set()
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
        result[posting_id] = dedupe_posting_skills(item.skills)

    if unknown:
        raise ValueError(f"Unknown posting IDs returned: {', '.join(sorted(unknown)[:5])}")
    if duplicates:
        raise ValueError(f"Duplicate posting IDs returned: {', '.join(sorted(duplicates)[:5])}")
    missing = expected_ids - seen_ids
    if missing:
        raise ValueError(f"Missing posting IDs: {', '.join(sorted(missing)[:5])}")
    return result

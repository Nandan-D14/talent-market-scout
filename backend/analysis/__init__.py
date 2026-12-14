"""Deterministic market metrics, recommendations, and report evidence."""

from .compensation import MIN_COMPARABLE_SALARIES, PERIOD_MULTIPLIERS, compute_compensation_metrics
from .demand import can_use_recency, compute_demand_metrics, parse_posting_date
from .insights import build_insights
from .outlook import build_hiring_outlook, permitted_outlooks
from .recommendations import build_recommendations
from .skill_counts import merge_skill_counts
from .summary import build_fallback_summary, interpretation_options

__all__ = [
    "MIN_COMPARABLE_SALARIES",
    "PERIOD_MULTIPLIERS",
    "build_fallback_summary",
    "build_hiring_outlook",
    "build_insights",
    "build_recommendations",
    "can_use_recency",
    "compute_compensation_metrics",
    "compute_demand_metrics",
    "interpretation_options",
    "merge_skill_counts",
    "parse_posting_date",
    "permitted_outlooks",
]

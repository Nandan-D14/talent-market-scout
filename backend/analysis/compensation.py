import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TypedDict

from backend.brief import CompensationMetrics, JobPosting, SalaryCalculation

from .salary_normalization import PERIOD_MULTIPLIERS as PERIOD_MULTIPLIERS, normalize_pay


MIN_COMPARABLE_SALARIES = 3


@dataclass
class _Benchmark:
    currency: str | None
    preferred_currency: str | None
    selected: list[SalaryCalculation]
    other_currency_counts: dict[str, int]


class _SalaryStatistics(TypedDict, total=False):
    median: float
    p25: float
    p75: float
    min_observed: float
    max_observed: float


def compute_compensation_metrics(
    postings: list[JobPosting], *, default_currency: str | None = None, preferred_currency: str | None = None,
    evidence: dict[str, SalaryCalculation] | None = None,
) -> CompensationMetrics:
    records = [normalize_pay(posting, default_currency) for posting in postings]
    if evidence is not None:
        evidence.update((posting.source_id, row) for posting, row in zip(postings, records))
    excluded = Counter(row.exclusion_reason for row in records)

    benchmark = _select_benchmark(records, default_currency, preferred_currency)
    _mark_comparability(records, benchmark)
    assumptions = _conversion_assumptions(postings, records, benchmark, excluded)

    analyzed = len(postings)
    predicted_excluded = excluded["Predicted pay"]
    disclosed_count = analyzed - predicted_excluded - excluded["No pay listed"]
    excluded_incomparable = (
        excluded["Invalid salary bounds"]
        + excluded["Unknown currency"]
        + excluded["Unclear or conflicting pay period"]
        + sum(benchmark.other_currency_counts.values())
    )
    values = [row.annual_amount for row in benchmark.selected if row.annual_amount is not None]
    comparable_count = len(values)
    stats: _SalaryStatistics = {}
    withheld_reason = None
    if comparable_count >= MIN_COMPARABLE_SALARIES:
        stats, extreme_count = _salary_statistics(values)
        if extreme_count:
            assumptions.append(f"Retained {extreme_count} unusually distant salary observation(s) beyond the outer IQR fences.")
    else:
        withheld_reason = _withheld_reason(analyzed, disclosed_count, predicted_excluded, comparable_count, benchmark.currency)

    return CompensationMetrics(
        analyzed_postings=analyzed,
        disclosed_count=disclosed_count,
        predicted_excluded_count=predicted_excluded,
        disclosure_rate=round(disclosed_count / analyzed, 4) if analyzed > 0 else 0.0,
        comparable_count=comparable_count,
        excluded_incomparable_count=excluded_incomparable,
        currency=benchmark.currency,
        pay_period="annual",
        withheld_reason=withheld_reason,
        conversion_assumptions=assumptions,
        **stats,
    )


def _select_benchmark(
    records: list[SalaryCalculation], default_currency: str | None, preferred_currency: str | None,
) -> _Benchmark:
    preferred = (preferred_currency or "").strip().upper() or None
    candidates: dict[str, list[SalaryCalculation]] = defaultdict(list)
    for row in records:
        if row.currency and row.annual_amount is not None:
            candidates[row.currency].append(row)
    currency = preferred if preferred and preferred in candidates else min(
        candidates, key=lambda code: (-len(candidates[code]), code != default_currency, code), default=None,
    )
    return _Benchmark(
        currency=currency,
        preferred_currency=preferred,
        selected=candidates[currency] if currency else [],
        other_currency_counts={code: len(group) for code, group in sorted(candidates.items()) if code != currency},
    )


def _mark_comparability(records: list[SalaryCalculation], benchmark: _Benchmark) -> None:
    sufficient_observations = len(benchmark.selected) >= MIN_COMPARABLE_SALARIES
    for row in records:
        if row.annual_amount is None:
            continue
        if row.currency != benchmark.currency:
            row.exclusion_reason = f"Outside the {benchmark.currency} benchmark"
            continue
        row.comparable = True
        row.included = sufficient_observations
        if not row.included:
            row.exclusion_reason = "Fewer than three comparable salaries"


def _conversion_assumptions(
    postings: list[JobPosting],
    records: list[SalaryCalculation],
    benchmark: _Benchmark,
    excluded: Counter[str | None],
) -> list[str]:
    selected_currency = benchmark.currency
    preferred = benchmark.preferred_currency
    selected_records = benchmark.selected
    excluded_currencies = benchmark.other_currency_counts
    predicted_excluded = excluded["Predicted pay"]
    ambiguous_period_excluded = excluded["Unclear or conflicting pay period"]
    invalid_bounds_excluded = excluded["Invalid salary bounds"]
    missing_currency_excluded = excluded["Unknown currency"]
    selected = [post for post, row in zip(postings, records) if row.comparable]
    assumptions: list[str] = []
    if selected_currency and selected_currency == preferred:
        assumptions.append(
            f"Prioritized requested preferred currency ({selected_currency}) for comparable salary estimates."
        )
    elif preferred and selected_currency:
        assumptions.append(
            f"Preferred currency ({preferred}) had no disclosed postings; reported observed {selected_currency} "
            "salaries without applying unverified FX conversion."
        )
    if any(p.salary_min and p.salary_max and p.salary_min != p.salary_max for p in selected):
        assumptions.append("Salary ranges use the midpoint of the stated minimum and maximum.")
    if any(p.salary_min is None or p.salary_max is None for p in selected):
        assumptions.append("Single-bound disclosures use the stated minimum or maximum.")
    if any(r.period == "hourly" for r in selected_records):
        assumptions.append("Hourly pay converted to annual at 2,080 hours/year (40 hours/week × 52 weeks).")
    if any(r.period == "daily" for r in selected_records):
        assumptions.append("Daily pay converted to annual at 260 workdays/year (5 days/week × 52 weeks).")
    if any(r.period == "weekly" for r in selected_records):
        assumptions.append("Weekly pay converted to annual at 52 weeks/year.")
    if any(r.period == "monthly" for r in selected_records):
        assumptions.append("Monthly pay converted to annual at 12 months/year.")
    if any(r.period_source == "assumed" for r in selected_records):
        assumptions.append("Structured salary fields without an explicit pay period were treated as annual.")
    if predicted_excluded > 0:
        assumptions.append(
            f"Excluded {predicted_excluded} Adzuna-predicted salary estimate(s) from employer-disclosed pay."
        )
    if excluded_currencies and selected_currency:
        summary = ", ".join(f"{count} {curr}" for curr, count in sorted(excluded_currencies.items()))
        assumptions.append(
            f"Excluded mixed-currency disclosures ({summary}) to keep estimates in {selected_currency}."
        )
    if ambiguous_period_excluded > 0:
        assumptions.append(
            f"Excluded {ambiguous_period_excluded} salary disclosure(s) with an unclear or conflicting pay period."
        )
    if invalid_bounds_excluded > 0:
        assumptions.append(
            f"Excluded {invalid_bounds_excluded} salary disclosure(s) with non-positive or inverted bounds."
        )
    if missing_currency_excluded > 0:
        assumptions.append(
            f"Excluded {missing_currency_excluded} salary disclosure(s) with unknown currency."
        )
    return assumptions


def _salary_statistics(values: list[float]) -> tuple[_SalaryStatistics, int]:
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    spread = q3 - q1
    extreme = sum(value < q1 - 3 * spread or value > q3 + 3 * spread for value in values)
    return {
        "median": round(statistics.median(values), 2),
        "p25": round(q1, 2),
        "p75": round(q3, 2),
        "min_observed": round(min(values), 2),
        "max_observed": round(max(values), 2),
    }, extreme


def _withheld_reason(
    analyzed: int, disclosed_count: int, predicted_excluded: int, comparable_count: int, selected_currency: str | None,
) -> str:
    if analyzed == 0:
        withheld_reason = "No postings were available to analyze compensation."
    elif disclosed_count == 0:
        if predicted_excluded > 0:
            withheld_reason = (
                f"No employer-disclosed salaries were found ({predicted_excluded} predicted estimate(s) excluded)."
            )
        else:
            withheld_reason = "No employer-disclosed salaries were found in the analyzed postings."
    else:
        currency_note = f" {selected_currency}" if selected_currency else ""
        withheld_reason = (
            f"Only {comparable_count} comparable{currency_note} salary observation(s) available "
            f"(minimum {MIN_COMPARABLE_SALARIES} required for median and middle 50% estimates)."
        )
    return withheld_reason

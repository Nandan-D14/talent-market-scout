import re

from backend.brief import JobPosting, SalaryCalculation, SalaryPeriod


PERIOD_MULTIPLIERS: dict[SalaryPeriod, float] = {
    "annual": 1.0,
    "monthly": 12.0,
    "weekly": 52.0,
    "daily": 260.0,
    "hourly": 2080.0,
}


_HOURLY_CUE = re.compile(r"(?:\bper\s+hour\b|/\s*(?:hr|hour)\b|\bhourly\b)", re.IGNORECASE)


_DAILY_CUE = re.compile(r"(?:\bper\s+day\b|/\s*day\b|\bdaily\s+rate\b)", re.IGNORECASE)


_WEEKLY_CUE = re.compile(r"(?:\bper\s+week\b|/\s*(?:wk|week)\b|\bweekly\b)", re.IGNORECASE)


_MONTHLY_CUE = re.compile(r"(?:\bper\s+month\b|/\s*(?:mo|month)\b|\bmonthly\b)", re.IGNORECASE)


_ANNUAL_CUE = re.compile(r"(?:\bper\s+year\b|\bper\s+annum\b|/\s*(?:yr|year)\b|\bannual(?:ly)?\b|\bp\.?\s*a\.?\b)", re.IGNORECASE)


def normalize_pay(posting: JobPosting, default_currency: str | None) -> SalaryCalculation:
    low, high = posting.salary_min, posting.salary_max
    row = SalaryCalculation(currency=(posting.salary_currency or default_currency or "").strip().upper() or None)
    if posting.salary_period:
        row.period, row.period_source = posting.salary_period, "explicit"
    if low is None and high is None:
        row.exclusion_reason = "No pay listed"
    elif posting.salary_is_predicted:
        row.exclusion_reason = "Predicted pay"
    elif ((low is not None and low <= 0) or (high is not None and high <= 0)
          or (low is not None and high is not None and low > high)):
        row.exclusion_reason = "Invalid salary bounds"
    elif not row.currency:
        row.exclusion_reason = "Unknown currency"
    if row.exclusion_reason:
        return row

    amount = (low + high) / 2 if low is not None and high is not None else (low or high)
    assert amount is not None
    if row.period is None and not posting.original_period:
        text = f"{posting.title} {posting.description}"
        cues: dict[SalaryPeriod, re.Pattern[str]] = {
            "annual": _ANNUAL_CUE, "monthly": _MONTHLY_CUE, "weekly": _WEEKLY_CUE,
            "daily": _DAILY_CUE, "hourly": _HOURLY_CUE,
        }
        matches = [name for name, pattern in cues.items() if pattern.search(text)]
        if len(matches) == 1:
            period = matches[0]
            # A mention of "monthly reporting" or "40 hours per week" alone
            # cannot establish a subannual pay rate.
            cue_near_pay = any(
                re.search(r"(?:\b(?:pay|paid|paying|rate|salary|wage|compensation)\b|[$€£₹]|\d[\d,.]*\s*$)",
                          text[max(0, m.start() - 25):m.start()], re.I)
                or re.match(r"\s*(?:pay|rate|salary|wage|compensation|[$€£₹]|\d)", text[m.end():], re.I)
                for m in cues[period].finditer(text)
            )
            if (period == "annual" or (cue_near_pay and (
                    (period == "hourly" and amount < 1000) or (period == "daily" and 50 <= amount < 1000)
                    or period in ("weekly", "monthly")))):
                row.period, row.period_source = period, "inferred"
        elif not matches and amount >= 1000:
            row.period, row.period_source = "annual", "assumed"
    if row.period is None:
        row.exclusion_reason = "Unclear or conflicting pay period"
        return row
    row.multiplier = PERIOD_MULTIPLIERS[row.period]
    row.annual_amount = amount * row.multiplier
    return row

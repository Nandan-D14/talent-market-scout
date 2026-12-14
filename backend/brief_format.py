def format_amount(amount: float, currency: str | None) -> str:
    prefix = f"{currency} " if currency else ""
    return prefix + f"{amount:,.2f}".rstrip("0").rstrip(".")


def format_percent(share: float) -> str:
    return f"{share * 100:.1f}%"

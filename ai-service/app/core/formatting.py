from decimal import ROUND_HALF_UP, Decimal

NOT_APPLICABLE = "N/A"


def format_percent(value: float | None) -> str:
    return NOT_APPLICABLE if value is None else f"{_round(value, 2)}%"


def format_hours(value: float | None) -> str:
    return NOT_APPLICABLE if value is None else f"{_round(value, 4)} h"


def _round(value: float, decimals: int) -> Decimal:
    """Round half up, as dashboards do, instead of half to even."""
    return Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)

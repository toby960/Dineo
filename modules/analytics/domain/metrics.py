"""Pure metric math. Definitions are documented in modules/analytics/README.md."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

MAX_RANGE_DAYS = 366


def business_date(occurred_at: datetime, timezone: str) -> date:
    """Calendar date of an instant in the location's timezone (midnight boundary)."""
    if occurred_at.tzinfo is None:
        raise ValueError("occurred_at must be timezone-aware")
    return occurred_at.astimezone(ZoneInfo(timezone)).date()


def round_div(numerator: int, denominator: int) -> int:
    """Integer division rounded half-up (away from zero for .5); 0 when denominator is 0."""
    if denominator == 0:
        return 0
    q = Decimal(numerator) / Decimal(denominator)
    return int(q.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def average_order_value_minor(net_sales_minor: int, orders: int) -> int:
    return round_div(net_sales_minor, orders)


def percentile_nearest_rank(values: Sequence[float], p: float) -> float | None:
    """Nearest-rank percentile: the smallest value with at least p% of values <= it.

    rank = ceil(p/100 * n), 1-based, over ascending values. None for an empty input.
    """
    if not 0 < p <= 100:
        raise ValueError("p must be in (0, 100]")
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass(frozen=True)
class DurationStats:
    count: int
    avg_seconds: int | None
    p50_seconds: int | None
    p90_seconds: int | None


def duration_stats(seconds: Sequence[float]) -> DurationStats:
    """Stats over non-negative durations; negative values (clock skew) are excluded."""
    valid = [s for s in seconds if s >= 0]
    if not valid:
        return DurationStats(0, None, None, None)
    avg = Decimal(str(sum(valid))) / Decimal(len(valid))
    p50 = percentile_nearest_rank(valid, 50)
    p90 = percentile_nearest_rank(valid, 90)
    if p50 is None or p90 is None:  # unreachable: valid is non-empty
        raise RuntimeError("percentile of a non-empty sample was None")
    return DurationStats(
        len(valid),
        int(avg.quantize(Decimal(1), rounding=ROUND_HALF_UP)),
        int(Decimal(str(p50)).quantize(Decimal(1), rounding=ROUND_HALF_UP)),
        int(Decimal(str(p90)).quantize(Decimal(1), rounding=ROUND_HALF_UP)),
    )


def seconds_between(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


def validate_range(start: date, end: date) -> None:
    if end < start:
        raise ValueError("'to' must not be before 'from'")
    if (end - start) >= timedelta(days=MAX_RANGE_DAYS):
        raise ValueError(f"range must be at most {MAX_RANGE_DAYS} days")


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]

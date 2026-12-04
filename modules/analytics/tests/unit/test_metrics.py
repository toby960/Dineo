from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from modules.analytics.domain.metrics import (
    average_order_value_minor,
    business_date,
    days,
    duration_stats,
    percentile_nearest_rank,
    round_div,
    seconds_between,
    validate_range,
)

NY = "America/New_York"


def test_business_date_across_midnight_in_new_york() -> None:
    # EST (UTC-5): 04:30Z is 23:30 the previous local day; 05:30Z is 00:30 local
    assert business_date(datetime(2026, 11, 21, 4, 30, tzinfo=UTC), NY) == date(2026, 11, 20)
    assert business_date(datetime(2026, 11, 21, 5, 30, tzinfo=UTC), NY) == date(2026, 11, 21)
    # EDT (UTC-4) in summer
    assert business_date(datetime(2026, 7, 1, 3, 59, tzinfo=UTC), NY) == date(2026, 6, 30)
    assert business_date(datetime(2026, 7, 1, 4, 0, tzinfo=UTC), NY) == date(2026, 7, 1)
    assert business_date(datetime(2026, 11, 21, 4, 30, tzinfo=UTC), "UTC") == date(2026, 11, 21)
    with pytest.raises(ValueError):
        business_date(datetime(2026, 1, 1), NY)


def test_aov_and_rounding_half_up() -> None:
    assert average_order_value_minor(4400, 3) == 1467  # 1466.67
    assert average_order_value_minor(1001, 2) == 501  # 500.5 rounds up
    assert average_order_value_minor(1000, 3) == 333
    assert average_order_value_minor(0, 0) == 0  # no orders: 0, not an error
    assert round_div(-1001, 2) == -501
    assert isinstance(average_order_value_minor(10, 3), int)


def test_percentile_nearest_rank() -> None:
    assert percentile_nearest_rank([], 50) is None
    assert percentile_nearest_rank([7], 90) == 7
    vals = [600, 200, 300]
    assert percentile_nearest_rank(vals, 50) == 300
    assert percentile_nearest_rank(vals, 90) == 600
    ten = list(range(1, 11))
    assert percentile_nearest_rank(ten, 50) == 5
    assert percentile_nearest_rank(ten, 90) == 9
    assert percentile_nearest_rank(ten, 100) == 10
    with pytest.raises(ValueError):
        percentile_nearest_rank(ten, 0)


def test_duration_stats_excludes_negative_and_rounds() -> None:
    s = duration_stats([600, 300, 200, -5])
    assert (s.count, s.avg_seconds, s.p50_seconds, s.p90_seconds) == (3, 367, 300, 600)
    assert duration_stats([]).count == 0 and duration_stats([]).avg_seconds is None
    assert duration_stats([0.4, 0.6]).avg_seconds == 1  # 0.5 half-up


def test_seconds_between_and_ranges() -> None:
    a = datetime(2026, 1, 1, 12, tzinfo=UTC)
    b = datetime(2026, 1, 1, 12, 5, tzinfo=UTC)
    assert seconds_between(a, b) == 300
    assert seconds_between(None, b) is None
    validate_range(date(2026, 1, 1), date(2026, 12, 31))
    with pytest.raises(ValueError):
        validate_range(date(2026, 1, 2), date(2026, 1, 1))
    with pytest.raises(ValueError):
        validate_range(date(2026, 1, 1), date(2027, 1, 2))
    assert days(date(2026, 1, 30), date(2026, 2, 1)) == [
        date(2026, 1, 30),
        date(2026, 1, 31),
        date(2026, 2, 1),
    ]

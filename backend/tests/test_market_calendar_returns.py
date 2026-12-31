from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.timeutils import IST
from app.services.market_data.calendar import MarketCalendar
from app.services.market_data.returns import compute_performance

CAL = MarketCalendar()


def ist(y, m, d, hh, mm) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=IST).astimezone(UTC)


class TestCalendar:
    def test_regular_session_bounds_are_0915_to_1530_ist(self):
        b = CAL.session_bounds(date(2026, 3, 10))
        assert b.open_utc == ist(2026, 3, 10, 9, 15)
        assert b.close_utc == ist(2026, 3, 10, 15, 30)

    @pytest.mark.parametrize(
        ("when", "state", "reason"),
        [
            (ist(2026, 3, 10, 8, 30), "closed", "before_open"),
            (ist(2026, 3, 10, 9, 5), "pre_open", None),
            (ist(2026, 3, 10, 12, 0), "open", None),
            (ist(2026, 3, 10, 15, 30), "closed", "after_close"),
            (ist(2026, 3, 14, 12, 0), "closed", "weekend"),
            (ist(2026, 1, 26, 12, 0), "closed", "holiday"),  # Republic Day
        ],
    )
    def test_status(self, when, state, reason):
        s = CAL.status(when)
        assert (s.state, s.reason) == (state, reason)

    def test_next_open_skips_weekend_and_holidays(self):
        s = CAL.status(ist(2026, 3, 13, 16, 0))  # Friday evening
        assert s.next_open == ist(2026, 3, 16, 9, 15)

    def test_last_completed_session_waits_for_settle_time(self):
        after_close = ist(2026, 3, 10, 15, 40)
        assert CAL.last_completed_session(after_close) == date(2026, 3, 10)
        assert CAL.last_completed_session(after_close, timedelta(minutes=15)) == date(2026, 3, 9)

    def test_dates_beyond_the_holiday_data_assume_weekdays_and_say_so(self):
        far = date(2040, 6, 5)  # a Tuesday
        assert CAL.is_session(far) and not CAL.is_verified(far)
        assert CAL.is_session(date(2026, 3, 10)) and CAL.is_verified(date(2026, 3, 10))
        assert not CAL.is_session(date(2040, 6, 9))  # Saturday


def _daily(n: int, start_price: float = 100.0, step: float = 1.0):
    d, out = date(2025, 1, 1), []
    price = start_price
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            out.append((CAL.bar_start_for_day(d), price))
            price += step
    return out


class TestPerformance:
    def test_returns_over_windows(self):
        rows = _daily(300)  # 100, 101, ... 399
        p = compute_performance(rows)
        last = rows[-1][1]
        assert p.returns_pct["1d"] == pytest.approx((last / (last - 1) - 1) * 100, abs=0.001)
        assert p.returns_pct["1m"] == pytest.approx((last / (last - 21) - 1) * 100, abs=0.001)
        assert p.returns_pct["1y"] == pytest.approx((last / (last - 252) - 1) * 100, abs=0.001)
        assert p.high_52w == last and p.low_52w == last - 251
        assert p.volatility_30d_pct is not None and p.volatility_30d_pct > 0

    def test_short_history_gives_none_instead_of_guessing(self):
        p = compute_performance(_daily(10))
        assert p.returns_pct["1d"] is not None and p.returns_pct["5d"] is not None
        assert p.returns_pct["1m"] is None and p.returns_pct["1y"] is None
        assert p.volatility_30d_pct is None

    def test_gaps_in_history_invalidate_the_window(self):
        rows = _daily(60)
        gapped = rows[:20] + rows[50:]  # a month of missing bars
        p = compute_performance(gapped)
        assert p.returns_pct["1m"] is None  # 21 bars back is far more than a month in calendar time

    def test_empty_history(self):
        p = compute_performance([])
        assert p.last_close is None and p.bars_used == 0

    def test_ytd_uses_last_close_of_previous_year(self):
        rows = []
        for d, price in ((date(2025, 12, 30), 100.0), (date(2025, 12, 31), 110.0), (date(2026, 1, 2), 121.0)):
            rows.append((CAL.bar_start_for_day(d), price))
        assert compute_performance(rows).ytd_return_pct == pytest.approx(10.0)

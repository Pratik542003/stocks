"""Entry points and measurement windows that cannot look ahead.

The rule for every window: the entry price must be one that could have been observed AT OR AFTER
the moment the news was published, and the exit must lie strictly after the entry.

Daily horizons ("k trading days") end at the close of the k-th session that OPENS at or after
the entry time. This makes the different entry bases consistent:

* ``next_open``: news arrived while the market was closed (overnight, weekend, holiday, after
  hours). Entry = the next session's opening price, so 1 day = that whole first session.
* ``session_close``: news arrived during a session and only daily bars exist. The same-day price
  path may already include the reaction, so entry = that session's close and 1 day = the next
  session. The reaction inside the news day itself is deliberately not measured.
* ``intraday``: news arrived during a session and intraday bars exist. Entry = the open of the
  first bar that starts at or after publication.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from app.core.timeutils import IST, ensure_utc
from app.services.market_data.calendar import MarketCalendar

EntryBasis = Literal["next_open", "session_close", "intraday"]

DAY_HORIZONS = {"1d": 1, "3d": 3, "5d": 5, "20d": 20}
INTRADAY_HORIZONS = {"15m": 15, "1h": 60}
ALL_HORIZONS = ("15m", "1h", "1d", "3d", "5d", "20d")
SESSION_MINUTES = 375  # 09:15-15:30


@dataclass(frozen=True, slots=True)
class DailyEntry:
    basis: EntryBasis  # next_open or session_close (daily data only)
    time: datetime  # UTC moment the entry price becomes observable
    session: date  # session whose bar supplies the entry price
    field: Literal["open", "close"]


def effective_publication(published_at: datetime, precision: str | None) -> datetime:
    """Date-only items (e.g. SEBI circulars) have no time of day, so count them as published at
    the very end of that day in IST. Assuming any earlier time could use prices from before the
    news existed."""
    published_at = ensure_utc(published_at)
    if precision == "date":
        day = published_at.astimezone(IST).date()
        return datetime.combine(day, time(23, 59, 59), tzinfo=IST).astimezone(UTC)
    return published_at


def daily_entry(t: datetime, cal: MarketCalendar) -> DailyEntry:
    """Entry for daily-bar measurement given the moment `t` the news became available."""
    t = ensure_utc(t)
    day = t.astimezone(IST).date()
    if cal.is_session(day):
        bounds = cal.session_bounds(day)
        if t < bounds.open_utc:
            return DailyEntry("next_open", bounds.open_utc, day, "open")
        if t < bounds.close_utc:
            return DailyEntry("session_close", bounds.close_utc, day, "close")
        day = cal.next_session_on_or_after(day + timedelta(days=1))
    else:
        day = cal.next_session_on_or_after(day)
    return DailyEntry("next_open", cal.session_bounds(day).open_utc, day, "open")


def horizon_session(entry: DailyEntry, k: int, cal: MarketCalendar) -> date:
    """Date of the k-th session opening at or after the entry time (k >= 1)."""
    day = entry.time.astimezone(IST).date()
    found = 0
    for _ in range(k * 3 + 20):
        if cal.is_session(day) and cal.session_bounds(day).open_utc >= entry.time:
            found += 1
            if found == k:
                return day
        day += timedelta(days=1)
    raise ValueError("calendar search exhausted")  # unreachable for sane k


def grid_start(t: datetime, step_minutes: int, cal: MarketCalendar) -> tuple[datetime, bool]:
    """Start of the first intraday bar at or after `t` on a grid anchored at the session open.

    Returns (start, market_was_open). When the market was closed at `t`, the first bar of the
    next session is returned, since that is the first possible price.
    """
    t = ensure_utc(t)
    day = t.astimezone(IST).date()
    step = timedelta(minutes=step_minutes)
    if cal.is_session(day):
        b = cal.session_bounds(day)
        if t <= b.open_utc:
            return b.open_utc, False
        if t < b.close_utc:
            n = -((b.open_utc - t) // step)  # ceil((t - open) / step)
            start = b.open_utc + n * step
            if start < b.close_utc:
                return start, True
        day += timedelta(days=1)
    day = cal.next_session_on_or_after(day)
    return cal.session_bounds(day).open_utc, False


def session_end(start: datetime, cal: MarketCalendar) -> datetime:
    return cal.session_bounds(start.astimezone(IST).date()).close_utc

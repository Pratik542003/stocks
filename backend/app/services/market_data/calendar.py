"""Indian equity-market trading calendar and market status.

Holidays come from the `exchange_calendars` XBOM (BSE) calendar. NSE and BSE share their
holiday list in practice, and NSE is not shipped as its own calendar. The library only records
holidays up to a fixed year; beyond that range, weekdays are assumed to be sessions and the
result is flagged `calendar_verified=False` so callers can say so. Special sessions the
calendar does not know about (e.g. Muhurat trading) fall back to the regular 09:15-15:30 hours.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import Literal

import pandas as pd

from app.core.timeutils import IST, ensure_utc

logger = logging.getLogger(__name__)

REGULAR_OPEN = time(9, 15)
REGULAR_CLOSE = time(15, 30)
PRE_OPEN_START = time(9, 0)

MarketState = Literal["open", "pre_open", "closed"]
ClosedReason = Literal["weekend", "holiday", "before_open", "after_close"]


@lru_cache(maxsize=1)
def _calendar():  # type: ignore[no-untyped-def]
    import exchange_calendars as xc

    try:
        return xc.get_calendar("XBOM")
    except Exception:  # library missing data or incompatible: degrade to weekday-only
        logger.exception("trading calendar unavailable; assuming Mon-Fri sessions")
        return None


@dataclass(frozen=True, slots=True)
class SessionBounds:
    session_date: date
    open_utc: datetime
    close_utc: datetime


@dataclass(frozen=True, slots=True)
class MarketStatus:
    state: MarketState
    reason: ClosedReason | None
    as_of: datetime
    today_is_session: bool
    next_open: datetime
    last_completed_session: date | None
    calendar_verified: bool


def _nominal(d: date) -> SessionBounds:
    return SessionBounds(
        d,
        datetime.combine(d, REGULAR_OPEN, tzinfo=IST).astimezone(UTC),
        datetime.combine(d, REGULAR_CLOSE, tzinfo=IST).astimezone(UTC),
    )


class MarketCalendar:
    def __init__(self) -> None:
        self._cal = _calendar()
        self._sessions: dict[date, bool] = {}
        self._bounds: dict[date, SessionBounds] = {}

    def _in_range(self, d: date) -> bool:
        if self._cal is None:
            return False
        ts = pd.Timestamp(d)
        return bool(self._cal.bound_min() <= ts <= self._cal.bound_max())

    def is_verified(self, d: date) -> bool:
        """True when the library actually knows the holidays for this date."""
        return self._in_range(d)

    def is_session(self, d: date) -> bool:
        cached = self._sessions.get(d)
        if cached is None:
            if self._in_range(d):
                cached = bool(self._cal.is_session(pd.Timestamp(d)))  # type: ignore[union-attr]
            else:
                cached = d.weekday() < 5
            self._sessions[d] = cached
        return cached

    def session_bounds(self, d: date) -> SessionBounds:
        """Open/close (UTC) for a session date, using regular hours when the calendar has none."""
        bounds = self._bounds.get(d)
        if bounds is None:
            if self._in_range(d) and self.is_session(d):
                ts = pd.Timestamp(d)
                bounds = SessionBounds(
                    d,
                    ensure_utc(self._cal.session_open(ts).to_pydatetime()),  # type: ignore[union-attr]
                    ensure_utc(self._cal.session_close(ts).to_pydatetime()),  # type: ignore[union-attr]
                )
            else:
                bounds = _nominal(d)
            self._bounds[d] = bounds
        return bounds

    def sessions_between(self, start: date, end: date) -> list[date]:
        """Session dates in [start, end] inclusive."""
        days = (start + timedelta(days=n) for n in range((end - start).days + 1))
        return [d for d in days if self.is_session(d)]

    def next_session_on_or_after(self, d: date) -> date:
        while not self.is_session(d):
            d += timedelta(days=1)
        return d

    def previous_session_before(self, d: date) -> date:
        d -= timedelta(days=1)
        while not self.is_session(d):
            d -= timedelta(days=1)
        return d

    def last_completed_session(self, now: datetime, settle: timedelta = timedelta(0)) -> date:
        """Latest session whose close (plus `settle`) is at or before `now`."""
        now = ensure_utc(now)
        d = now.astimezone(IST).date()
        for _ in range(15):
            if self.is_session(d) and self.session_bounds(d).close_utc + settle <= now:
                return d
            d -= timedelta(days=1)
        return d

    def last_started_session(self, now: datetime, settle: timedelta = timedelta(0)) -> date:
        """Latest session that opened at least `settle` ago (it may still be in progress)."""
        now = ensure_utc(now)
        d = now.astimezone(IST).date()
        for _ in range(15):
            if self.is_session(d) and self.session_bounds(d).open_utc + settle <= now:
                return d
            d -= timedelta(days=1)
        return d

    def status(self, now: datetime) -> MarketStatus:
        now = ensure_utc(now)
        today = now.astimezone(IST).date()
        is_session = self.is_session(today)
        state: MarketState = "closed"
        reason: ClosedReason | None = None
        if not is_session:
            reason = "weekend" if today.weekday() >= 5 else "holiday"
        else:
            bounds = self.session_bounds(today)
            pre_open = datetime.combine(today, PRE_OPEN_START, tzinfo=IST).astimezone(UTC)
            if now < pre_open:
                reason = "before_open"
            elif now < bounds.open_utc:
                state = "pre_open"
            elif now < bounds.close_utc:
                state = "open"
            else:
                reason = "after_close"
        if is_session and now < self.session_bounds(today).open_utc:
            next_day = today
        else:
            next_day = self.next_session_on_or_after(today + timedelta(days=1))
        return MarketStatus(
            state=state,
            reason=reason,
            as_of=now,
            today_is_session=is_session,
            next_open=self.session_bounds(next_day).open_utc,
            last_completed_session=self.last_completed_session(now),
            calendar_verified=self.is_verified(today) and self.is_verified(next_day),
        )

    def bar_start_for_day(self, d: date) -> datetime:
        """Timestamp (UTC) used for a daily bar: the session open of that date."""
        return self.session_bounds(d).open_utc

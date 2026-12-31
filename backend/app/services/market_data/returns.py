"""Historical return statistics computed from stored daily bars (pandas)."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from app.core.timeutils import IST

# Lookbacks in trading sessions (about 21 sessions per month).
WINDOWS: dict[str, int] = {"1d": 1, "5d": 5, "1m": 21, "3m": 63, "6m": 126, "1y": 252}
TRADING_DAYS_PER_YEAR = 252


@dataclass(slots=True)
class PerformanceSummary:
    as_of: datetime | None = None
    last_close: float | None = None
    returns_pct: dict[str, float | None] = field(default_factory=dict)
    ytd_return_pct: float | None = None
    high_52w: float | None = None  # highest close in the last 252 sessions
    low_52w: float | None = None
    volatility_30d_pct: float | None = None  # annualised, from daily log returns
    bars_used: int = 0


def _series(rows: Sequence[tuple[datetime, float]]) -> pd.Series:
    idx = pd.DatetimeIndex([ts.astimezone(IST).date() for ts, _ in rows])
    return pd.Series([v for _, v in rows], index=idx, dtype="float64").sort_index()


def compute_performance(rows: Sequence[tuple[datetime, float]]) -> PerformanceSummary:
    """Returns over standard windows from (bar start, adjusted close) pairs, oldest first.

    A window is `None` when history is too short or has gaps (the bar N sessions back is
    implausibly far in calendar time). Adjusted closes are used so dividends and splits do not
    show up as price moves.
    """
    summary = PerformanceSummary(returns_pct={k: None for k in WINDOWS})
    if not rows:
        return summary
    s = _series(rows)
    s = s[~s.index.duplicated(keep="last")]
    summary.bars_used = len(s)
    summary.as_of = rows[-1][0]
    last = float(s.iloc[-1])
    summary.last_close = round(last, 4)
    last_day = s.index[-1]

    for label, n in WINDOWS.items():
        if len(s) <= n:
            continue
        base_day, base = s.index[-1 - n], float(s.iloc[-1 - n])
        if (last_day - base_day).days > n * 1.6 + 7 or base <= 0:
            continue
        summary.returns_pct[label] = round((last / base - 1) * 100, 3)

    prior_year = s[s.index.year < last_day.year]
    if len(prior_year) and (last_day - prior_year.index[-1]).days <= 15 + last_day.dayofyear:
        base = float(prior_year.iloc[-1])
        if base > 0:
            summary.ytd_return_pct = round((last / base - 1) * 100, 3)

    window = s.iloc[-TRADING_DAYS_PER_YEAR:]
    summary.high_52w, summary.low_52w = round(float(window.max()), 4), round(float(window.min()), 4)
    if len(s) > 20:
        logret = (s.iloc[-31:] / s.iloc[-31:].shift(1)).dropna().map(math.log)
        if len(logret) >= 15:
            summary.volatility_30d_pct = round(float(logret.std(ddof=1)) * math.sqrt(TRADING_DAYS_PER_YEAR) * 100, 2)
    return summary

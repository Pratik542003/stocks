from datetime import date
from typing import Literal

from pydantic import Field

from app.models.enums import PriceInterval
from app.schemas.common import APIModel, UTCDatetime

PRICE_DISCLAIMER = (
    "Prices are observed data from a free, unofficial provider: delayed by about 15 minutes, "
    "possibly incomplete, and not suitable for trading decisions. Returns describe the past only."
)

DataStatus = Literal["delayed", "stale", "unavailable", "synthetic"]


class DataQuality(APIModel):
    """How much to trust the numbers next to it."""

    kind: Literal["observed"] = "observed"
    status: DataStatus = Field(
        description="`delayed`: current as of the last session but not real-time. `stale`: behind the "
        "market. `unavailable`: nothing stored. `synthetic`: offline demo data, not real prices."
    )
    provider: str
    is_delayed: bool
    is_synthetic: bool
    latest_bar_at: UTCDatetime | None
    expected_session: date | None = Field(None, description="Most recent session we expect data for (IST date)")
    note: str
    warnings: list[str] = Field(
        default_factory=list,
        description="Issues found in the returned bars: missing sessions, extreme moves that may be "
        "unadjusted corporate actions, bars on closed days",
    )


class PriceBarRead(APIModel):
    ts: UTCDatetime = Field(description="Bar START time (UTC). Daily bars start at the 09:15 IST session open")
    open: float | None
    high: float | None
    low: float | None
    close: float
    adj_close: float | None
    volume: int | None
    pct_change: float | None = Field(None, description="Close-to-close % change vs the previous bar")
    is_final: bool = Field(description="False while the bar is still forming or may be revised")


class PerformanceRead(APIModel):
    as_of: UTCDatetime | None
    last_close: float | None
    returns_pct: dict[str, float | None] = Field(
        description="Percent change in adjusted close over 1d, 5d, 1m (21 sessions), 3m, 6m and 1y; "
        "null when history is too short or has gaps"
    )
    ytd_return_pct: float | None
    high_52w: float | None = Field(None, description="Highest close in the last 252 sessions")
    low_52w: float | None
    volatility_30d_pct: float | None = Field(None, description="Annualised, from 30 sessions of daily returns")
    bars_used: int


class StockPrices(APIModel):
    ticker: str
    name: str
    currency: Literal["INR"] = "INR"
    interval: PriceInterval
    data: DataQuality
    count: int
    bars: list[PriceBarRead] = Field(description="Oldest first")
    performance: PerformanceRead | None = Field(
        None, description="Computed from stored daily bars; only for `interval=1d`"
    )
    disclaimer: str = PRICE_DISCLAIMER


class MarketStatusRead(APIModel):
    state: Literal["open", "pre_open", "closed"]
    reason: Literal["weekend", "holiday", "before_open", "after_close"] | None
    as_of: UTCDatetime
    today_is_session: bool
    next_open: UTCDatetime
    last_completed_session: date | None
    calendar_verified: bool = Field(
        description="False when holidays for these dates are unknown, so weekdays were assumed open"
    )
    hours_ist: str = "09:15-15:30 (pre-open from 09:00)"


class IndexSnapshot(APIModel):
    symbol: str
    name: str
    sector: str | None
    is_benchmark: bool
    last_close: float | None
    previous_close: float | None
    change: float | None
    change_pct: float | None
    as_of: UTCDatetime | None
    is_partial: bool = Field(description="True when the latest bar is a still-forming session")
    returns_pct: dict[str, float | None]
    data: DataQuality


class Mover(APIModel):
    ticker: str
    name: str
    sector: str | None
    close: float
    change_pct: float


class Breadth(APIModel):
    session_date: date | None
    advancers: int
    decliners: int
    unchanged: int
    with_data: int
    universe_size: int
    note: str = "Counts tracked stocks only (NIFTY 50 + NIFTY Bank + SENSEX), not the whole exchange."


class MarketOverview(APIModel):
    generated_at: UTCDatetime
    market: MarketStatusRead
    benchmarks: list[IndexSnapshot]
    sectors: list[IndexSnapshot]
    breadth: Breadth
    top_gainers: list[Mover]
    top_losers: list[Mover]
    provider: str
    disclaimer: str = PRICE_DISCLAIMER


class RefreshRequest(APIModel):
    scopes: list[Literal["stocks", "indices", "sectors"]] = Field(
        default_factory=lambda: ["stocks", "indices", "sectors"]
    )
    tickers: list[str] | None = Field(None, max_length=100, description="Limit to these tickers / index symbols")
    interval: PriceInterval = PriceInterval.DAY_1
    days: int | None = Field(
        None, ge=1, le=3650, description="Force a re-fetch of this many days (intraday history is limited by Yahoo)"
    )
    force: bool = False


class SymbolRefresh(APIModel):
    symbol: str
    kind: Literal["stock", "index"]
    status: Literal["ok", "up_to_date", "no_data", "failed"]
    bars_fetched: int
    bars_changed: int
    error: str | None


class RefreshResult(APIModel):
    provider: str
    interval: PriceInterval
    ok: int
    up_to_date: int
    no_data: int
    failed: int
    bars_changed: int
    duration_ms: float
    results: list[SymbolRefresh]

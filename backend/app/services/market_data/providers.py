"""Market-data providers.

A provider turns (symbol, interval, date range) into normalised OHLCV bars. Anything that can
fetch prices can be plugged in by implementing `MarketDataProvider`; paid vendors would live
next to `YahooProvider`. Providers never guess: an unknown symbol yields no bars, and a
failure raises `ProviderError`, so the service can report "unavailable" instead of inventing data.
"""

import asyncio
import hashlib
import logging
import math
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from app.core.timeutils import IST
from app.models.enums import PriceInterval
from app.services.market_data.calendar import MarketCalendar

logger = logging.getLogger(__name__)

# Yahoo only serves limited history for intraday bars.
MAX_LOOKBACK_DAYS = {PriceInterval.MIN_15: 58, PriceInterval.HOUR_1: 720, PriceInterval.DAY_1: 36500}
INTERVAL_MINUTES = {PriceInterval.MIN_15: 15, PriceInterval.HOUR_1: 60}


class ProviderError(Exception):
    """The provider could not answer (network, rate limit, unexpected format). Worth retrying."""


@dataclass(frozen=True, slots=True)
class PriceBar:
    ts: datetime  # bar START, UTC. Daily bars use the session open of their date.
    open: float | None
    high: float | None
    low: float | None
    close: float
    adj_close: float | None
    volume: int | None


class MarketDataProvider(Protocol):
    name: str
    is_delayed: bool
    is_synthetic: bool

    async def fetch(
        self, symbol: str, interval: PriceInterval, start: date, end: date
    ) -> list[PriceBar]:
        """Bars for dates in [start, end] inclusive. Empty list when the symbol has no data."""
        ...


def clamp_start(interval: PriceInterval, start: date, today: date) -> date:
    return max(start, today - timedelta(days=MAX_LOOKBACK_DAYS[interval]))


def _num(value: object) -> float | None:
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


class YahooProvider:
    """Free Yahoo Finance data through `yfinance` (unofficial; personal, non-commercial use).

    NSE/BSE quotes are delayed by about 15 minutes, so every bar is marked delayed.
    """

    name = "yahoo"
    is_delayed = True
    is_synthetic = False

    def __init__(self, calendar: MarketCalendar | None = None) -> None:
        self.calendar = calendar or MarketCalendar()

    async def fetch(
        self, symbol: str, interval: PriceInterval, start: date, end: date
    ) -> list[PriceBar]:
        return await asyncio.to_thread(self._fetch_sync, symbol, interval, start, end)

    def _fetch_sync(
        self, symbol: str, interval: PriceInterval, start: date, end: date
    ) -> list[PriceBar]:
        try:
            import yfinance as yf

            yf.config.debug.hide_exceptions = False
            frame = yf.Ticker(symbol).history(
                start=start.isoformat(),
                end=(end + timedelta(days=1)).isoformat(),  # Yahoo's end is exclusive
                interval=interval.value,
                auto_adjust=False,
                actions=False,
            )
        except Exception as exc:
            # Yahoo reports unknown/delisted symbols and empty ranges as exceptions.
            if type(exc).__name__ in {"YFPricesMissingError", "YFTzMissingError"}:
                logger.info("no data from yahoo", extra={"symbol": symbol, "reason": str(exc)[:120]})
                return []
            raise ProviderError(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
        return self._to_bars(frame, interval)

    def _to_bars(self, frame, interval: PriceInterval) -> list[PriceBar]:  # type: ignore[no-untyped-def]
        bars: list[PriceBar] = []
        if frame is None or len(frame) == 0:
            return bars
        for stamp, row in frame.iterrows():
            close = _num(row.get("Close"))
            if close is None:
                continue
            local = stamp.to_pydatetime()
            if local.tzinfo is None:
                local = local.replace(tzinfo=IST)
            if interval is PriceInterval.DAY_1:
                ts = self.calendar.bar_start_for_day(local.astimezone(IST).date())
            else:
                ts = local.astimezone(UTC)
            volume = _num(row.get("Volume"))
            bars.append(
                PriceBar(
                    ts=ts,
                    open=_num(row.get("Open")),
                    high=_num(row.get("High")),
                    low=_num(row.get("Low")),
                    close=close,
                    adj_close=_num(row.get("Adj Close")),
                    volume=int(volume) if volume is not None else None,
                )
            )
        return sorted(bars, key=lambda b: b.ts)


class SampleProvider:
    """Deterministic SYNTHETIC prices for offline demos. Not real market data.

    A seeded random walk on the real trading calendar, so the API and charts can be exercised
    without a network. Every row is stored with provider="sample" and the API flags it as
    `synthetic`; it is never the default and must not be used to judge anything.
    """

    name = "sample"
    is_delayed = True
    is_synthetic = True

    def __init__(self, calendar: MarketCalendar | None = None) -> None:
        self.calendar = calendar or MarketCalendar()

    async def fetch(
        self, symbol: str, interval: PriceInterval, start: date, end: date
    ) -> list[PriceBar]:
        if interval is not PriceInterval.DAY_1:
            return []  # synthetic intraday data would be misleading; refuse
        seed = int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16)
        base = 100 + seed % 4000
        # Walk from a fixed epoch so overlapping ranges produce identical bars.
        epoch = date(2020, 1, 1)
        sessions = self.calendar.sessions_between(epoch, end)
        rng = random.Random(seed)
        price = float(base)
        bars: list[PriceBar] = []
        for d in sessions:
            ret = rng.gauss(0.0003, 0.012)
            open_ = price
            price = max(price * (1 + ret), 1.0)
            high = max(open_, price) * (1 + abs(rng.gauss(0, 0.003)))
            low = min(open_, price) * (1 - abs(rng.gauss(0, 0.003)))
            volume = int(rng.uniform(0.5, 1.5) * 1_000_000)  # always drawn, keeping the walk range-independent
            if d >= start:
                bars.append(
                    PriceBar(
                        ts=self.calendar.bar_start_for_day(d),
                        open=round(open_, 2), high=round(high, 2), low=round(low, 2),
                        close=round(price, 2), adj_close=round(price, 2), volume=volume,
                    )
                )  # fmt: skip
        return bars


def build_provider(name: str, calendar: MarketCalendar | None = None) -> MarketDataProvider:
    if name == "sample":
        return SampleProvider(calendar)
    if name == "yahoo":
        return YahooProvider(calendar)
    raise ValueError(f"Unknown market data provider: {name}")

"""Fetches, normalises and stores price bars, and reports how trustworthy they are."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.timeutils import IST, ensure_utc, utc_now
from app.models.enums import PriceInterval
from app.models.market import Company, MarketIndex
from app.repositories.market import Kind, MarketRepository, PriceRow
from app.services.market_data.calendar import MarketCalendar
from app.services.market_data.providers import (
    INTERVAL_MINUTES,
    MarketDataProvider,
    PriceBar,
    ProviderError,
    build_provider,
    clamp_start,
)

logger = logging.getLogger(__name__)

DataStatus = Literal["delayed", "stale", "unavailable", "synthetic"]
SymbolStatus = Literal["ok", "up_to_date", "no_data", "failed"]
Scope = Literal["stocks", "indices", "sectors"]

DEFAULT_INTRADAY_DAYS = {PriceInterval.MIN_15: 30, PriceInterval.HOUR_1: 90}
# Re-fetch a little history each run so provisional bars are replaced by their final values.
OVERLAP_DAYS = {PriceInterval.DAY_1: 5, PriceInterval.HOUR_1: 3, PriceInterval.MIN_15: 3}


@dataclass(slots=True)
class SymbolResult:
    symbol: str
    kind: Kind
    status: SymbolStatus
    bars_fetched: int = 0
    bars_changed: int = 0
    error: str | None = None


@dataclass(slots=True)
class RefreshReport:
    provider: str
    interval: PriceInterval
    results: list[SymbolResult] = field(default_factory=list)
    duration_ms: float = 0.0

    def count(self, status: SymbolStatus) -> int:
        return sum(1 for r in self.results if r.status == status)

    @property
    def bars_changed(self) -> int:
        return sum(r.bars_changed for r in self.results)


@dataclass(slots=True)
class PriceStatus:
    status: DataStatus
    latest_bar_at: datetime | None
    expected_session: date | None
    note: str


@dataclass(slots=True)
class _Target:
    kind: Kind
    entity_id: int
    label: str
    provider_symbol: str | None
    start: date | None = None


class MarketDataService:
    def __init__(
        self,
        settings: Settings,
        provider: MarketDataProvider | None = None,
        calendar: MarketCalendar | None = None,
    ) -> None:
        self.settings = settings
        self.calendar = calendar or MarketCalendar()
        self.provider = provider or build_provider(settings.market_provider, self.calendar)
        self._delay = timedelta(minutes=settings.market_delay_minutes)

    # --- finality and freshness --------------------------------------------------------
    def is_final(self, ts: datetime, interval: PriceInterval, now: datetime) -> bool:
        """A bar is final once its period ended and the provider's delay has passed."""
        if interval is PriceInterval.DAY_1:
            end = self.calendar.session_bounds(ts.astimezone(IST).date()).close_utc
        else:
            end = ts + timedelta(minutes=INTERVAL_MINUTES[interval])
        return now >= end + self._delay

    def price_status(
        self, latest: PriceRow | None, interval: PriceInterval, provider: str, now: datetime | None = None
    ) -> PriceStatus:
        """How current the newest stored bar is. Nothing is ever labelled real-time."""
        now = ensure_utc(now or utc_now())
        if latest is None:
            return PriceStatus("unavailable", None, None, "No price data has been stored for this symbol.")
        latest_day = latest.ts.astimezone(IST).date()
        if interval is PriceInterval.DAY_1:
            expected = self.calendar.last_completed_session(now, self._delay)
        else:
            expected = self.calendar.last_started_session(now, self._delay)
        if provider == "sample":
            return PriceStatus("synthetic", latest.ts, expected, "SYNTHETIC demo data, not real prices.")
        if latest_day < expected:
            return PriceStatus(
                "stale", latest.ts, expected,
                f"Latest bar is for {latest_day}; the market last traded on {expected}. Refresh to update.",
            )  # fmt: skip
        return PriceStatus(
            "delayed", latest.ts, expected,
            "Free-provider data, delayed by roughly 15 minutes and unofficial. Not for trading decisions.",
        )

    # --- refresh -----------------------------------------------------------------------
    async def refresh(
        self,
        session: AsyncSession,
        *,
        scopes: list[Scope] | None = None,
        tickers: list[str] | None = None,
        interval: PriceInterval = PriceInterval.DAY_1,
        days: int | None = None,
        force: bool = False,
    ) -> RefreshReport:
        started = asyncio.get_running_loop().time()
        repo = MarketRepository(session)
        now = utc_now()
        scopes = scopes or ["stocks", "indices", "sectors"]
        targets = await self._targets(repo, scopes, tickers)
        report = RefreshReport(provider=self.provider.name, interval=interval)

        market_open = self.calendar.status(now).state == "open"
        full_days = days or (
            self.settings.market_daily_lookback_days
            if interval is PriceInterval.DAY_1
            else DEFAULT_INTRADAY_DAYS[interval]
        )
        today = now.astimezone(IST).date()
        full_start = clamp_start(interval, today - timedelta(days=full_days), today)
        expected = self.calendar.last_completed_session(now, self._delay)

        to_fetch: list[_Target] = []
        for t in targets:
            if not t.provider_symbol:
                report.results.append(SymbolResult(t.label, t.kind, "no_data", error="no provider symbol"))
                continue
            latest = await repo.latest_bar(t.kind, t.entity_id, interval, self.provider.name)
            t.start = full_start
            if latest is not None and days is None:
                latest_day = latest.ts.astimezone(IST).date()
                if (not force and interval is PriceInterval.DAY_1 and latest.is_final
                        and not market_open and latest_day >= expected):  # fmt: skip
                    report.results.append(SymbolResult(t.label, t.kind, "up_to_date"))
                    continue
                t.start = max(full_start, latest_day - timedelta(days=OVERLAP_DAYS[interval]))
            to_fetch.append(t)

        fetched = await self._fetch_all(to_fetch, interval, today)
        for t, outcome in zip(to_fetch, fetched, strict=True):
            if isinstance(outcome, Exception):
                report.results.append(SymbolResult(t.label, t.kind, "failed", error=str(outcome)))
                continue
            bars = self._clean(outcome, t.kind)
            if not bars:
                report.results.append(SymbolResult(t.label, t.kind, "no_data", error="provider returned no bars"))
                continue
            prev = await repo.previous_close(t.kind, t.entity_id, interval, self.provider.name, bars[0].ts)
            finality = {b.ts: self.is_final(b.ts, interval, now) for b in bars}
            changed = await repo.upsert_bars(
                t.kind, t.entity_id, interval, self.provider.name, bars,
                finality=finality, is_delayed=self.provider.is_delayed, fetched_at=now, previous_close=prev,
            )  # fmt: skip
            report.results.append(SymbolResult(t.label, t.kind, "ok", len(bars), changed))
        report.duration_ms = round((asyncio.get_running_loop().time() - started) * 1000, 1)
        logger.info(
            "price refresh finished",
            extra={"provider": report.provider, "interval": interval.value, "ok": report.count("ok"),
                   "no_data": report.count("no_data"), "failed": report.count("failed"),
                   "changed": report.bars_changed},
        )  # fmt: skip
        return report

    async def _targets(
        self, repo: MarketRepository, scopes: list[Scope], tickers: list[str] | None
    ) -> list[_Target]:
        wanted = {t.upper() for t in tickers} if tickers else None
        targets: list[_Target] = []
        if "stocks" in scopes:
            companies: list[Company] = list(await repo.active_companies())
            for c in companies:
                if wanted is None or c.ticker in wanted:
                    targets.append(_Target("stock", c.id, c.ticker, c.provider_symbol))
        index_scopes = {"indices", "sectors"} & set(scopes)
        if index_scopes:
            indices: list[MarketIndex] = list(await repo.indices())
            for i in indices:
                is_sector = i.sector_id is not None and not i.is_benchmark
                wanted_scope = ("sectors" in scopes and is_sector) or ("indices" in scopes and not is_sector)
                if i.symbol == "BANKNIFTY":  # a headline index and the banking sector index
                    wanted_scope = True
                if wanted_scope and (wanted is None or i.symbol in wanted):
                    targets.append(_Target("index", i.id, i.symbol, i.provider_symbol))
        return targets

    async def _fetch_all(
        self, targets: list[_Target], interval: PriceInterval, today: date
    ) -> list[list[PriceBar] | Exception]:
        sem = asyncio.Semaphore(self.settings.market_concurrency)

        async def one(t: _Target) -> list[PriceBar] | Exception:
            assert t.provider_symbol and t.start
            async with sem:
                last: Exception | None = None
                for attempt in range(self.settings.market_max_retries + 1):
                    try:
                        bars = await self.provider.fetch(t.provider_symbol, interval, t.start, today)
                        await asyncio.sleep(self.settings.market_request_delay_seconds)
                        return bars
                    except ProviderError as exc:
                        last = exc
                        logger.warning(
                            "price fetch failed",
                            extra={"symbol": t.provider_symbol, "attempt": attempt + 1, "error": str(exc)[:160]},
                        )
                        await asyncio.sleep(self.settings.market_retry_backoff_seconds * (2**attempt))
                    except Exception as exc:  # a provider bug must not abort the whole batch
                        logger.exception("unexpected provider error", extra={"symbol": t.provider_symbol})
                        return exc
                return last or ProviderError("unknown failure")

        return await asyncio.gather(*(one(t) for t in targets))

    @staticmethod
    def _clean(bars: list[PriceBar], kind: Kind) -> list[PriceBar]:
        """Drop impossible rows and provider filler; blank the meaningless zero volume of indices.

        Yahoo pads market holidays with a zero-volume copy of the previous close. A listed stock
        that really traded always has volume, so zero-volume stock bars are filler, not prices.
        """
        out: dict[datetime, PriceBar] = {}
        for b in bars:
            if b.close <= 0 or (b.high is not None and b.low is not None and b.high < b.low):
                continue
            if kind == "stock" and b.volume == 0:
                continue
            if kind == "index" and b.volume == 0:
                b = PriceBar(b.ts, b.open, b.high, b.low, b.close, b.adj_close, None)
            out[b.ts] = b
        return sorted(out.values(), key=lambda b: b.ts)

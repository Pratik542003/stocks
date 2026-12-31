"""Historical impact validation: how did prices actually move after news was published?

For each stored impact estimate we find the first price observable after the article's
publication time (see `windows.py`), measure the stock's return over each horizon, subtract the
benchmark's return over the identical window (abnormal return), and compare with the estimate.

Guards against look-ahead bias:
* entry prices come from bars at or after publication, never before (except the explicit
  ``previous_close`` reaction base, which is the last price BEFORE the news);
* only final bars are used, so a still-forming bar never leaks into a result;
* the volatility used to judge "meaningful" moves is computed from sessions before entry;
* date-only publication times count as end of day.

What it cannot do: prove causation. Other news, market-wide moves and noise all affect prices.
"""

import bisect
import logging
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutils import IST, ensure_utc, utc_now
from app.models.enums import EventType, ImpactLevel, PriceInterval, SentimentLabel
from app.repositories.backtest import AssessmentRow, BacktestRepository
from app.repositories.market import MarketRepository
from app.services.backtesting.metrics import Observation, meaningful_move_rate, summarise
from app.services.backtesting.windows import (
    ALL_HORIZONS,
    DAY_HORIZONS,
    INTRADAY_HORIZONS,
    SESSION_MINUTES,
    DailyEntry,
    daily_entry,
    effective_publication,
    grid_start,
    horizon_session,
    session_end,
)
from app.services.impact.engine import LEVEL_RANK
from app.services.market_data.calendar import MarketCalendar

logger = logging.getLogger(__name__)

ReactionBase = Literal["open", "previous_close"]
INTRADAY_ENTRY_TOLERANCE = timedelta(minutes=15)
EXAMPLE_COUNT = 5
TONE_SIGN = {SentimentLabel.POSITIVE: 1, SentimentLabel.NEGATIVE: -1, SentimentLabel.NEUTRAL: 0}
DIRECTION_SIGN = {"Bullish": 1, "Bearish": -1, "Neutral": 0, "Mixed": 0}


class BacktestError(Exception):
    """The run cannot be performed (for example no benchmark prices); the message is user-facing."""


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    horizons: tuple[str, ...] = ALL_HORIZONS
    benchmark: str = "NIFTY50"
    target: Literal["stock", "sector"] = "stock"
    relation: str | None = None  # direct | sector
    event_types: tuple[str, ...] | None = None
    since: datetime | None = None
    until: datetime | None = None
    include_sample: bool = False
    allow_synthetic: bool = False
    latency_minutes: int = 0  # delay between publication and the earliest possible action
    reaction_base: ReactionBase = "open"
    sigma_multiple: float = 1.0  # a move is "meaningful" beyond this many typical-size moves
    flag_min_level: str = "Moderate"
    min_sample: int = 30
    vol_window: int = 60
    min_vol_observations: int = 20

    def to_params(self) -> dict:  # type: ignore[type-arg]
        return {
            "horizons": list(self.horizons), "benchmark": self.benchmark, "target": self.target,
            "relation": self.relation, "event_types": list(self.event_types) if self.event_types else None,
            "since": self.since.isoformat() if self.since else None,
            "until": self.until.isoformat() if self.until else None,
            "include_sample": self.include_sample, "allow_synthetic": self.allow_synthetic,
            "latency_minutes": self.latency_minutes, "reaction_base": self.reaction_base,
            "sigma_multiple": self.sigma_multiple, "flag_min_level": self.flag_min_level,
            "min_sample": self.min_sample,
        }  # fmt: skip


@dataclass(frozen=True, slots=True)
class Bar:
    open: float | None
    close: float


@dataclass(slots=True)
class Series:
    """Final bars of one stock or index, indexed for fast lookup."""

    daily: dict[date, Bar] = field(default_factory=dict)
    m15: dict[datetime, Bar] = field(default_factory=dict)
    h1: dict[datetime, Bar] = field(default_factory=dict)
    _dates: list[date] = field(default_factory=list)

    def finish(self) -> "Series":
        self._dates = sorted(self.daily)
        return self

    @property
    def last_daily(self) -> date | None:
        return self._dates[-1] if self._dates else None

    def daily_sigma(
        self, before: date, inclusive: bool, window: int, min_obs: int, bench: "Series | None" = None
    ) -> float | None:
        """Typical size (std-dev, percent) of a daily move over sessions known at entry.

        With `bench`, the series is the daily ABNORMAL return (stock minus benchmark log return),
        the quantity the backtest actually tests; sessions missing from either series are skipped.
        """
        idx = (bisect.bisect_right if inclusive else bisect.bisect_left)(self._dates, before)
        days = self._dates[max(0, idx - window - 1) : idx]
        rets: list[float] = []
        for prev_day, day in zip(days, days[1:], strict=False):
            a, b = self.daily[prev_day].close, self.daily[day].close
            if a <= 0 or b <= 0:
                continue
            r = math.log(b / a)
            if bench is not None:
                pa, pb = bench.daily.get(prev_day), bench.daily.get(day)
                if pa is None or pb is None or pa.close <= 0 or pb.close <= 0:
                    continue
                r -= math.log(pb.close / pa.close)
            rets.append(r)
        if len(rets) < min_obs:
            return None
        return statistics.stdev(rets) * 100


@dataclass(slots=True)
class BacktestOutput:
    rows: list[dict]  # type: ignore[type-arg]
    summary: dict  # type: ignore[type-arg]


Measured = tuple[float, float, str, float | None]  # (return %, benchmark %, entry basis, sigma %)


def _ret(entry: float | None, end: float | None) -> float | None:
    if not entry or not end or entry <= 0 or end <= 0:
        return None
    return (end / entry - 1) * 100


def _tone_sign(o: Observation) -> int:
    return TONE_SIGN[SentimentLabel(o.tone)] if o.tone else 0


def _direction_sign(o: Observation) -> int:
    return o.direction


class BacktestEngine:
    def __init__(self, calendar: MarketCalendar | None = None) -> None:
        self.cal = calendar or MarketCalendar()

    # ------------------------------------------------------------------------------------
    async def run(
        self, session: AsyncSession, cfg: BacktestConfig, *, provider: str, provider_is_synthetic: bool
    ) -> BacktestOutput:
        bad = [h for h in cfg.horizons if h not in ALL_HORIZONS]
        if bad:
            raise BacktestError(f"Unknown horizon(s): {', '.join(bad)}. Choose from {', '.join(ALL_HORIZONS)}.")
        if provider_is_synthetic and not cfg.allow_synthetic:
            raise BacktestError(
                "Stored prices are synthetic demo data (MARKET_PROVIDER=sample); results would be "
                "meaningless. Load real prices, or pass allow_synthetic=true to exercise the pipeline."
            )
        repo = BacktestRepository(session)
        market = MarketRepository(session)
        rows = await repo.assessments(
            target=cfg.target, since=cfg.since, until=cfg.until, include_sample=cfg.include_sample,
            relation=cfg.relation, event_types=cfg.event_types,
        )  # fmt: skip
        now = utc_now()
        skipped: Counter[tuple[str, str]] = Counter()
        observations: dict[str, list[Observation]] = {h: [] for h in cfg.horizons}
        summary: dict = {  # type: ignore[type-arg]
            "provider": provider, "is_synthetic": provider_is_synthetic, "assessments": len(rows),
            "articles": len({r.article_id for r in rows}), "target": cfg.target, "benchmark": cfg.benchmark,
            "reaction_base": cfg.reaction_base,
        }
        if not rows:
            summary.update(observations={}, skipped={}, note="No stored impact estimates match the filters.")
            return BacktestOutput([], summary)

        index = await market.get_index(cfg.benchmark)
        if index is None:
            raise BacktestError(f"Unknown benchmark '{cfg.benchmark}'.")
        first_pub = min(r.published_at for r in rows)
        last_pub = max(r.published_at for r in rows)
        bench = await self._load_series(market, "index", index.id, provider, first_pub, last_pub, cfg)
        if not bench.daily:
            raise BacktestError(
                f"No stored prices for benchmark {cfg.benchmark}. Run POST /market/refresh (or "
                "scripts.fetch_prices) first."
            )

        targets = await self._target_series(market, rows, provider, first_pub, last_pub, cfg)
        summary["data_range"] = {
            "benchmark_first": min(bench.daily).isoformat(), "benchmark_last": max(bench.daily).isoformat(),
        }
        for row in rows:
            if row.published_at > now:
                for h in cfg.horizons:
                    skipped[(h, "future_publication")] += 1
                continue
            series = targets.get(row.target)
            if series is None or not series.daily:
                for h in cfg.horizons:
                    skipped[(h, "no_target_prices")] += 1
                continue
            self._measure(row, series, bench, cfg, observations, skipped)

        rows_out = self._aggregate(observations, cfg)
        summary["observations"] = {h: len(v) for h, v in observations.items()}
        summary["skipped"] = {
            h: {reason: n for (hh, reason), n in sorted(skipped.items()) if hh == h} for h in cfg.horizons
        }
        summary["examples"] = self._examples(observations)
        return BacktestOutput(rows_out, summary)

    # --- data loading --------------------------------------------------------------------
    async def _load_series(
        self, market: MarketRepository, kind: str, entity_id: int, provider: str,
        first_pub: datetime, last_pub: datetime, cfg: BacktestConfig,
    ) -> Series:  # fmt: skip
        lookback = timedelta(days=int(cfg.vol_window * 1.7) + 10)
        s = Series()
        for r in await market.bars(kind, entity_id, PriceInterval.DAY_1, provider,  # type: ignore[arg-type]
                                   start=first_pub - lookback, end=last_pub + timedelta(days=50)):  # fmt: skip
            s.daily[r.ts.astimezone(IST).date()] = Bar(r.open, r.close)
        for interval, store in ((PriceInterval.MIN_15, s.m15), (PriceInterval.HOUR_1, s.h1)):
            for r in await market.bars(kind, entity_id, interval, provider,  # type: ignore[arg-type]
                                       start=first_pub - timedelta(days=2), end=last_pub + timedelta(days=6)):  # fmt: skip
                store[ensure_utc(r.ts)] = Bar(r.open, r.close)
        return s.finish()

    async def _target_series(
        self, market: MarketRepository, rows: list[AssessmentRow], provider: str,
        first_pub: datetime, last_pub: datetime, cfg: BacktestConfig,
    ) -> dict[str, Series]:  # fmt: skip
        out: dict[str, Series] = {}
        if cfg.target == "stock":
            wanted = {r.target: r.company_id for r in rows if r.company_id}
            for ticker, cid in wanted.items():
                out[ticker] = await self._load_series(market, "stock", cid, provider, first_pub, last_pub, cfg)
            return out
        by_sector = {i.sector_id: i for i in await market.indices() if i.sector_id is not None}
        for r in rows:
            index = by_sector.get(r.sector_id)
            if index is not None and r.target not in out:
                out[r.target] = await self._load_series(market, "index", index.id, provider, first_pub, last_pub, cfg)
        return out

    # --- measurement ---------------------------------------------------------------------
    def _measure(
        self, row: AssessmentRow, stock: Series, bench: Series, cfg: BacktestConfig,
        observations: dict[str, list[Observation]], skipped: Counter,  # type: ignore[type-arg]
    ) -> None:  # fmt: skip
        t = effective_publication(row.published_at, row.precision) + timedelta(minutes=cfg.latency_minutes)
        entry = self._daily_entry(t, stock, bench, cfg)
        for horizon in cfg.horizons:
            if horizon in DAY_HORIZONS:
                result = self._day_return(horizon, entry, stock, bench, cfg)
            else:
                result = self._intraday_return(horizon, t, stock, bench, cfg)
            if isinstance(result, str):
                skipped[(horizon, result)] += 1
                continue
            ret, bret, basis, sigma = result
            observations[horizon].append(
                Observation(
                    article_id=row.article_id, target=row.target, horizon=horizon, basis=basis,
                    ret=round(ret, 4), benchmark=round(bret, 4), sigma=sigma,
                    direction=DIRECTION_SIGN.get(row.direction, 0), direction_label=row.direction,
                    level=row.level, level_rank=LEVEL_RANK[ImpactLevel(row.level)], relation=row.relation,
                    event_type=row.event_type, tone=row.tone.value if row.tone else None,
                    headline=row.headline[:140], news_day=t.astimezone(IST).date().isoformat(),
                )
            )  # fmt: skip

    def _daily_entry(self, t: datetime, stock: Series, bench: Series, cfg: BacktestConfig) -> DailyEntry:
        entry = daily_entry(t, self.cal)
        if entry.basis == "session_close":
            # With intraday bars for both stock and benchmark, enter at the first bar after the news.
            start, was_open = grid_start(t, 15, self.cal)
            if was_open and start in stock.m15 and start in bench.m15 and stock.m15[start].open:
                return DailyEntry("intraday", start, entry.session, "open")
        elif cfg.reaction_base == "previous_close":
            prev = self.cal.previous_session_before(entry.session)
            return DailyEntry("next_open", entry.time, prev, "close")
        return entry

    def _day_return(
        self, horizon: str, entry: DailyEntry, stock: Series, bench: Series, cfg: BacktestConfig
    ) -> Measured | str:
        k = DAY_HORIZONS[horizon]
        end_day = horizon_session(entry, k, self.cal)
        if entry.basis == "intraday":
            entry_stock = stock.m15[entry.time].open
            entry_bench = bench.m15[entry.time].open
        else:
            sb, bb = stock.daily.get(entry.session), bench.daily.get(entry.session)
            if sb is None or bb is None:
                return self._missing(entry.session, stock, bench)
            entry_stock = sb.open if entry.field == "open" else sb.close
            entry_bench = bb.open if entry.field == "open" else bb.close
        se, be = stock.daily.get(end_day), bench.daily.get(end_day)
        if se is None or be is None:
            return self._missing(end_day, stock, bench)
        ret, bret = _ret(entry_stock, se.close), _ret(entry_bench, be.close)
        if ret is None or bret is None:
            return "missing_bar"
        sigma = None
        daily_sigma = stock.daily_sigma(
            entry.session, entry.field == "close", cfg.vol_window, cfg.min_vol_observations, bench
        )
        if daily_sigma is not None:
            sessions = float(k)
            if entry.basis == "intraday":
                remaining = (session_end(entry.time, self.cal) - entry.time).total_seconds() / 60
                sessions += remaining / SESSION_MINUTES
            sigma = round(daily_sigma * math.sqrt(sessions), 4)
        return ret, bret, entry.basis, sigma

    def _intraday_return(
        self, horizon: str, t: datetime, stock: Series, bench: Series, cfg: BacktestConfig
    ) -> Measured | str:
        minutes = INTRADAY_HORIZONS[horizon]
        found = self._intraday_pair(minutes, t, stock, bench)
        if found is None:
            return "intraday_unavailable"
        (entry_s, end_s, entry_b, end_b), was_open, start = found
        ret, bret = _ret(entry_s, end_s), _ret(entry_b, end_b)
        if ret is None or bret is None:
            return "intraday_unavailable"
        daily_sigma = stock.daily_sigma(
            start.astimezone(IST).date(), False, cfg.vol_window, cfg.min_vol_observations, bench
        )
        sigma = round(daily_sigma * math.sqrt(minutes / SESSION_MINUTES), 4) if daily_sigma is not None else None
        return ret, bret, "intraday" if was_open else "next_open", sigma

    def _intraday_pair(
        self, minutes: int, t: datetime, stock: Series, bench: Series
    ) -> tuple[tuple[float | None, float | None, float | None, float | None], bool, datetime] | None:
        """(entry/exit prices of stock and benchmark) from 15-minute bars, else 1-hour bars."""
        start, was_open = grid_start(t, 15, self.cal)
        last = start + timedelta(minutes=minutes - 15)
        if last + timedelta(minutes=15) <= session_end(start, self.cal) and all(
            ts in store for store in (stock.m15, bench.m15) for ts in (start, last)
        ):
            prices = (stock.m15[start].open, stock.m15[last].close, bench.m15[start].open, bench.m15[last].close)
            return prices, was_open, start
        if minutes == 60:
            start, was_open = grid_start(t, 60, self.cal)
            if was_open and start - t > INTRADAY_ENTRY_TOLERANCE:
                return None  # the next hourly bar is too long after the news to be a fair entry
            if start + timedelta(minutes=60) <= session_end(start, self.cal) and all(
                start in store for store in (stock.h1, bench.h1)
            ):
                prices = (stock.h1[start].open, stock.h1[start].close, bench.h1[start].open, bench.h1[start].close)
                return prices, was_open, start
        return None

    @staticmethod
    def _missing(day: date, stock: Series, bench: Series) -> str:
        latest = [s.last_daily for s in (stock, bench) if s.last_daily is not None]
        return "horizon_not_elapsed" if latest and day > min(latest) else "missing_bar"

    # --- aggregation -----------------------------------------------------------------------
    def _aggregate(self, observations: dict[str, list[Observation]], cfg: BacktestConfig) -> list[dict]:  # type: ignore[type-arg]
        flag_rank = LEVEL_RANK[ImpactLevel(cfg.flag_min_level)]
        groupers = {
            "overall": lambda o: "all",
            "event_type": lambda o: o.event_type,
            "sentiment": lambda o: o.tone,
            "direction": lambda o: o.direction_label,
            "impact_level": lambda o: o.level,
            "relation": lambda o: o.relation,
            "entry_basis": lambda o: o.basis,
        }
        out: list[dict] = []  # type: ignore[type-arg]
        for horizon, obs in observations.items():
            baseline = meaningful_move_rate(obs, cfg.sigma_multiple)
            for group_type, key in groupers.items():
                buckets: dict[str, list[Observation]] = defaultdict(list)
                for o in obs:
                    value = key(o)
                    if value is not None:
                        buckets[value].append(o)
                for value, members in sorted(buckets.items()):
                    stats = summarise(
                        members,
                        sign_of=_tone_sign if group_type == "sentiment" else _direction_sign,
                        sigma_multiple=cfg.sigma_multiple, flag_min_rank=flag_rank, min_sample=cfg.min_sample,
                        baseline_move_rate=baseline,
                    )  # fmt: skip
                    if group_type == "sentiment":
                        stats["accuracy_of"] = "news tone (Positive=up, Negative=down), not the impact estimate"
                    out.append(
                        {
                            "horizon": horizon, "group_type": group_type, "group_value": value,
                            "event_type": EventType(value) if group_type == "event_type" else None,
                            "sentiment_label": SentimentLabel(value) if group_type == "sentiment" else None,
                            "sample_size": stats["observations"], "avg_return": stats["avg_return_pct"],
                            "avg_benchmark_return": stats["avg_benchmark_return_pct"],
                            "avg_abnormal_return": stats["avg_abnormal_return_pct"],
                            "directional_accuracy": stats["directional_accuracy"],
                            "false_positive_rate": stats["false_positive_rate"], "metrics": stats,
                        }
                    )  # fmt: skip
        return out

    def _examples(self, observations: dict[str, list[Observation]]) -> dict:  # type: ignore[type-arg]
        """A few worked cases at the primary horizon so a human can sanity-check the numbers."""
        horizon = "1d" if "1d" in observations else next(iter(observations), None)
        scored = [o for o in observations.get(horizon or "", []) if o.direction != 0 and o.abnormal != 0]

        def card(o: Observation) -> dict:  # type: ignore[type-arg]
            return {
                "headline": o.headline, "target": o.target, "predicted": o.direction_label, "impact": o.level,
                "return_pct": o.ret, "benchmark_pct": o.benchmark, "abnormal_pct": round(o.abnormal, 4),
                "entry": o.basis,
            }  # fmt: skip

        hits = sorted((o for o in scored if (o.abnormal > 0) == (o.direction > 0)), key=lambda o: -abs(o.abnormal))
        misses = sorted((o for o in scored if (o.abnormal > 0) != (o.direction > 0)), key=lambda o: -abs(o.abnormal))
        return {
            "horizon": horizon,
            "hits": [card(o) for o in hits[:EXAMPLE_COUNT]],
            "misses": [card(o) for o in misses[:EXAMPLE_COUNT]],
        }

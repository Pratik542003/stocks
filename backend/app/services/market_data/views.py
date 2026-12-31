"""Builders for the market API responses (prices, overview, data-quality labels)."""

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutils import IST, utc_now
from app.models.enums import PriceInterval
from app.repositories.market import Kind, MarketRepository, PriceRow
from app.schemas.market import (
    Breadth,
    DataQuality,
    IndexSnapshot,
    MarketOverview,
    MarketStatusRead,
    Mover,
    PerformanceRead,
    PriceBarRead,
)
from app.services.market_data.calendar import MarketCalendar
from app.services.market_data.returns import PerformanceSummary, compute_performance
from app.services.market_data.service import MarketDataService

TOP_MOVERS = 5
EXTREME_MOVE_PCT = 20.0  # large for an index-heavy large-cap universe; usually a corporate action
OVERVIEW_BARS = 30  # enough for the 1d, 5d and 1m returns shown on the dashboard


def bar_read(row: PriceRow) -> PriceBarRead:
    return PriceBarRead(
        ts=row.ts, open=row.open, high=row.high, low=row.low, close=row.close, adj_close=row.adj_close,
        volume=row.volume, pct_change=row.pct_change, is_final=row.is_final,
    )  # fmt: skip


def performance_read(p: PerformanceSummary) -> PerformanceRead:
    return PerformanceRead(
        as_of=p.as_of, last_close=p.last_close, returns_pct=p.returns_pct, ytd_return_pct=p.ytd_return_pct,
        high_52w=p.high_52w, low_52w=p.low_52w, volatility_30d_pct=p.volatility_30d_pct, bars_used=p.bars_used,
    )  # fmt: skip


def quality_warnings(rows: list[PriceRow], interval: PriceInterval, calendar: MarketCalendar) -> list[str]:
    """Problems visible in a run of daily bars. Reported, never silently repaired."""
    if interval is not PriceInterval.DAY_1 or not rows:
        return []
    out: list[str] = []
    days = {r.ts.astimezone(IST).date() for r in rows}
    first, last = min(days), max(days)
    missing = [d for d in calendar.sessions_between(first, last) if d not in days and calendar.is_verified(d)]
    if missing:
        shown = ", ".join(d.isoformat() for d in missing[:5])
        out.append(
            f"{len(missing)} trading session(s) have no bar ({shown}{'...' if len(missing) > 5 else ''}); "
            "the provider has gaps, so changes across them span more than one session."
        )
    extreme = [r for r in rows if r.pct_change is not None and abs(r.pct_change) > EXTREME_MOVE_PCT]
    for r in extreme[:3]:
        out.append(
            f"Daily move of {r.pct_change:+.1f}% on {r.ts.astimezone(IST).date()}: may be a corporate action "
            "(split, demerger) the provider did not adjust for. Verify before relying on returns across it."
        )
    odd = [d for d in sorted(days) if calendar.is_verified(d) and not calendar.is_session(d)]
    if odd:
        out.append(
            f"Bar(s) on dates the exchange calendar lists as closed ({', '.join(d.isoformat() for d in odd[:3])}): "
            "special session such as Muhurat trading, or a provider artefact."
        )
    return out


def data_quality(
    service: MarketDataService, latest: PriceRow | None, interval: PriceInterval, warnings: list[str] | None = None
) -> DataQuality:
    status = service.price_status(latest, interval, service.provider.name)
    return DataQuality(
        status=status.status,
        provider=service.provider.name,
        is_delayed=service.provider.is_delayed,
        is_synthetic=service.provider.is_synthetic,
        latest_bar_at=status.latest_bar_at,
        expected_session=status.expected_session,
        note=status.note,
        warnings=warnings or [],
    )


def _closes(rows: list[PriceRow]) -> list[tuple]:  # type: ignore[type-arg]
    return [(r.ts, r.adj_close if r.adj_close else r.close) for r in rows]


async def load_performance(
    repo: MarketRepository, kind: Kind, entity_id: int, provider: str, limit: int = 300
) -> PerformanceSummary:
    rows = await repo.bars(kind, entity_id, PriceInterval.DAY_1, provider, limit=limit)
    return compute_performance(_closes(rows))


async def build_overview(
    session: AsyncSession, service: MarketDataService, *, include_partial: bool = True
) -> MarketOverview:
    repo = MarketRepository(session)
    now = utc_now()
    provider = service.provider.name
    status = service.calendar.status(now)

    benchmarks: list[IndexSnapshot] = []
    sectors: list[IndexSnapshot] = []
    for index in await repo.indices():
        rows = await repo.bars(
            "index", index.id, PriceInterval.DAY_1, provider, limit=OVERVIEW_BARS, include_partial=include_partial
        )
        perf = compute_performance(_closes(rows))
        latest = rows[-1] if rows else None
        previous = rows[-2].close if len(rows) > 1 else None
        change = round(latest.close - previous, 4) if latest and previous else None
        snap = IndexSnapshot(
            symbol=index.symbol, name=index.name, sector=index.sector.name if index.sector else None,
            is_benchmark=index.is_benchmark, last_close=latest.close if latest else None,
            previous_close=previous, change=change,
            change_pct=round((latest.close / previous - 1) * 100, 3) if latest and previous else None,
            as_of=latest.ts if latest else None, is_partial=bool(latest and not latest.is_final),
            returns_pct=perf.returns_pct, data=data_quality(service, latest, PriceInterval.DAY_1),
        )  # fmt: skip
        # BANKNIFTY is both a headline index and the banking sector index; show it in both lists.
        if index.is_benchmark or index.symbol == "BANKNIFTY":
            benchmarks.append(snap)
        if index.sector_id is not None:
            sectors.append(snap)

    companies = {c.id: c for c in await repo.active_companies()}
    since = now - timedelta(days=12)
    by_company = await repo.recent_daily_by_company(provider, since, include_partial=include_partial)
    latest_per = {cid: bars[-1] for cid, bars in by_company.items() if cid in companies}
    session_date = max((b.ts.astimezone(IST).date() for b in latest_per.values()), default=None)
    movers: list[Mover] = []
    adv = dec = flat = 0
    for cid, bar in latest_per.items():
        # Only compare stocks that have a bar for the same session; a lagging symbol is not counted.
        if bar.ts.astimezone(IST).date() != session_date or bar.pct_change is None:
            continue
        company = companies[cid]
        if bar.pct_change > 0:
            adv += 1
        elif bar.pct_change < 0:
            dec += 1
        else:
            flat += 1
        movers.append(
            Mover(ticker=company.ticker, name=company.name,
                  sector=company.sector.name if company.sector else None,
                  close=bar.close, change_pct=round(bar.pct_change, 3))
        )  # fmt: skip
    movers.sort(key=lambda m: m.change_pct, reverse=True)
    return MarketOverview(
        generated_at=now,
        market=MarketStatusRead(
            state=status.state, reason=status.reason, as_of=status.as_of,
            today_is_session=status.today_is_session, next_open=status.next_open,
            last_completed_session=status.last_completed_session, calendar_verified=status.calendar_verified,
        ),
        benchmarks=benchmarks,
        sectors=sectors,
        breadth=Breadth(session_date=session_date, advancers=adv, decliners=dec, unchanged=flat,
                        with_data=adv + dec + flat, universe_size=len(companies)),
        top_gainers=[m for m in movers[:TOP_MOVERS] if m.change_pct > 0],
        top_losers=[m for m in reversed(movers[-TOP_MOVERS:]) if m.change_pct < 0],
        provider=provider,
    )  # fmt: skip

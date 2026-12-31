from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.enums import PriceInterval
from app.models.market import Company, IndexPrice, MarketIndex, StockPrice
from app.services.market_data.providers import PriceBar

Kind = Literal["stock", "index"]
PriceRow = StockPrice | IndexPrice


def _model(kind: Kind) -> tuple[type[StockPrice] | type[IndexPrice], str]:
    return (StockPrice, "company_id") if kind == "stock" else (IndexPrice, "index_id")


class MarketRepository:
    """Price storage. Flushes but never commits (the request/job scope commits)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- indices -----------------------------------------------------------------------
    async def indices(self) -> Sequence[MarketIndex]:
        stmt = select(MarketIndex).options(joinedload(MarketIndex.sector)).order_by(MarketIndex.id)
        return (await self.session.scalars(stmt)).all()

    async def get_index(self, symbol: str) -> MarketIndex | None:
        stmt = select(MarketIndex).where(func.upper(MarketIndex.symbol) == symbol.upper())
        return (await self.session.scalars(stmt)).first()

    async def active_companies(self) -> Sequence[Company]:
        stmt = select(Company).where(Company.is_active.is_(True)).order_by(Company.ticker)
        return (await self.session.scalars(stmt)).all()

    # --- bars --------------------------------------------------------------------------
    async def latest_ts(
        self, kind: Kind, entity_id: int, interval: PriceInterval, provider: str
    ) -> datetime | None:
        model, fk = _model(kind)
        stmt = select(func.max(model.ts)).where(
            getattr(model, fk) == entity_id, model.interval == interval, model.provider == provider
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def latest_bar(
        self, kind: Kind, entity_id: int, interval: PriceInterval, provider: str, *, final_only: bool = False
    ) -> PriceRow | None:
        model, fk = _model(kind)
        stmt = select(model).where(
            getattr(model, fk) == entity_id, model.interval == interval, model.provider == provider
        )
        if final_only:
            stmt = stmt.where(model.is_final.is_(True))
        return (await self.session.scalars(stmt.order_by(model.ts.desc()).limit(1))).first()

    async def previous_close(
        self, kind: Kind, entity_id: int, interval: PriceInterval, provider: str, before: datetime
    ) -> float | None:
        model, fk = _model(kind)
        stmt = (
            select(model.close)
            .where(getattr(model, fk) == entity_id, model.interval == interval,
                   model.provider == provider, model.ts < before, model.is_final.is_(True))
            .order_by(model.ts.desc())
            .limit(1)
        )  # fmt: skip
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def bars(
        self,
        kind: Kind,
        entity_id: int,
        interval: PriceInterval,
        provider: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        include_partial: bool = False,
        limit: int | None = None,
    ) -> list[PriceRow]:
        """Oldest first. With `limit`, the most recent `limit` bars in range are returned."""
        model, fk = _model(kind)
        stmt = select(model).where(
            getattr(model, fk) == entity_id, model.interval == interval, model.provider == provider
        )
        if start is not None:
            stmt = stmt.where(model.ts >= start)
        if end is not None:
            stmt = stmt.where(model.ts <= end)
        if not include_partial:
            stmt = stmt.where(model.is_final.is_(True))
        if limit is not None:
            rows = (await self.session.scalars(stmt.order_by(model.ts.desc()).limit(limit))).all()
            return list(reversed(rows))
        return list((await self.session.scalars(stmt.order_by(model.ts))).all())

    async def count_bars(self, kind: Kind, entity_id: int, interval: PriceInterval, provider: str) -> int:
        model, fk = _model(kind)
        stmt = select(func.count()).select_from(model).where(
            getattr(model, fk) == entity_id, model.interval == interval, model.provider == provider
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def recent_daily_by_company(
        self, provider: str, since: datetime, *, include_partial: bool = False
    ) -> dict[int, list[StockPrice]]:
        """Daily bars since `since`, per company, oldest first (for breadth and movers)."""
        stmt = (
            select(StockPrice)
            .where(StockPrice.interval == PriceInterval.DAY_1, StockPrice.provider == provider,
                   StockPrice.ts >= since)
            .order_by(StockPrice.company_id, StockPrice.ts)
        )  # fmt: skip
        if not include_partial:
            stmt = stmt.where(StockPrice.is_final.is_(True))
        out: dict[int, list[StockPrice]] = {}
        for row in (await self.session.scalars(stmt)).all():
            out.setdefault(row.company_id, []).append(row)
        return out

    async def upsert_bars(
        self,
        kind: Kind,
        entity_id: int,
        interval: PriceInterval,
        provider: str,
        bars: Sequence[PriceBar],
        *,
        finality: dict[datetime, bool],
        is_delayed: bool,
        fetched_at: datetime,
        previous_close: float | None,
    ) -> int:
        """Insert new bars and refresh existing ones; returns rows inserted or changed.

        `pct_change` is the close-to-close change from the previous bar in the series
        (`previous_close` seeds the first bar).
        """
        if not bars:
            return 0
        model, fk = _model(kind)
        ordered = sorted(bars, key=lambda b: b.ts)
        existing = {
            row.ts: row
            for row in (
                await self.session.scalars(
                    select(model).where(
                        getattr(model, fk) == entity_id, model.interval == interval,
                        model.provider == provider,
                        model.ts >= ordered[0].ts, model.ts <= ordered[-1].ts,
                    )
                )
            ).all()
        }  # fmt: skip
        changed = 0
        prev = previous_close
        new_rows: list[dict] = []  # type: ignore[type-arg]
        for bar in ordered:
            pct = round((bar.close / prev - 1) * 100, 4) if prev else None
            values = dict(
                open=bar.open, high=bar.high, low=bar.low, close=bar.close, adj_close=bar.adj_close,
                volume=bar.volume, pct_change=pct, is_delayed=is_delayed,
                is_final=finality.get(bar.ts, True), fetched_at=fetched_at,
            )  # fmt: skip
            row = existing.get(bar.ts)
            if row is None:
                new_rows.append({fk: entity_id, "ts": bar.ts, "interval": interval, "provider": provider, **values})
                changed += 1
            else:
                dirty = any(getattr(row, k) != v for k, v in values.items() if k != "fetched_at")
                if dirty:
                    for k, v in values.items():
                        setattr(row, k, v)
                    changed += 1
            prev = bar.close
        if new_rows:
            await self.session.execute(insert(model), new_rows)  # one batched statement, not one per row
        await self.session.flush()
        return changed

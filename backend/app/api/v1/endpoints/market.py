from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import CurrentSuperuser, DbSession
from app.core.timeutils import utc_now
from app.repositories.entities import EntityRepository
from app.schemas.common import ErrorResponse
from app.schemas.entities import SentimentTimeline
from app.schemas.market import (
    MarketOverview,
    MarketStatusRead,
    RefreshRequest,
    RefreshResult,
    SymbolRefresh,
)
from app.services.market_data.views import build_overview
from app.services.sentiment.aggregate import build_timeline

router = APIRouter(prefix="/market", tags=["Market"])


@router.get(
    "/overview",
    response_model=MarketOverview,
    summary="Indices, sector indices, breadth and top movers",
    description="Observed prices from the stored daily bars (free provider, delayed). Each index carries a "
    "`data` block saying whether it is `delayed`, `stale`, `unavailable` or `synthetic`. Breadth counts "
    "only the tracked stocks. Run `POST /market/refresh` (or the scheduler) to load prices.",
)
async def market_overview(
    request: Request,
    session: DbSession,
    include_partial: Annotated[
        bool, Query(description="Include a still-forming session bar (flagged `is_partial`)")
    ] = True,
) -> MarketOverview:
    return await build_overview(session, request.app.state.market_service, include_partial=include_partial)


@router.get("/status", response_model=MarketStatusRead, summary="Is the Indian equity market open?")
async def market_status(request: Request) -> MarketStatusRead:
    s = request.app.state.market_service.calendar.status(utc_now())
    return MarketStatusRead(
        state=s.state, reason=s.reason, as_of=s.as_of, today_is_session=s.today_is_session,
        next_open=s.next_open, last_completed_session=s.last_completed_session,
        calendar_verified=s.calendar_verified,
    )  # fmt: skip


@router.get(
    "/sentiment",
    response_model=SentimentTimeline,
    summary="Aggregate news sentiment across the market",
    description="What the *news said* (model-estimated tone) over the window, for scored non-duplicate "
    "articles that mention a tracked company or sector or have a classified event. It is not a price "
    "indicator, and sample fixtures are excluded unless `include_sample=true`.",
)
async def market_sentiment(
    session: DbSession,
    days: Annotated[int, Query(ge=1, le=365)] = 7,
    include_sample: bool = False,
) -> SentimentTimeline:
    rows = await EntityRepository(session).sentiment_rows_for_market(
        utc_now() - timedelta(days=days), include_sample=include_sample
    )
    return build_timeline(rows, subject_type="market", subject="Indian market news", window_days=days,
                          min_relevance=0.0)  # fmt: skip


@router.post(
    "/refresh",
    response_model=RefreshResult,
    summary="Fetch and store prices from the configured provider (superuser)",
    description="Idempotent. Re-fetches a few recent days so provisional bars are replaced by final values. "
    "Symbols the provider does not serve are reported as `no_data`, never filled in.",
    responses={403: {"model": ErrorResponse}},
)
async def refresh_prices(
    body: RefreshRequest, request: Request, session: DbSession, _: CurrentSuperuser
) -> RefreshResult:
    report = await request.app.state.market_service.refresh(
        session, scopes=body.scopes, tickers=body.tickers, interval=body.interval,
        days=body.days, force=body.force,
    )  # fmt: skip
    return RefreshResult(
        provider=report.provider, interval=report.interval, ok=report.count("ok"),
        up_to_date=report.count("up_to_date"), no_data=report.count("no_data"), failed=report.count("failed"),
        bars_changed=report.bars_changed, duration_ms=report.duration_ms,
        results=[SymbolRefresh(symbol=r.symbol, kind=r.kind, status=r.status, bars_fetched=r.bars_fetched,
                               bars_changed=r.bars_changed, error=r.error) for r in report.results],
    )  # fmt: skip

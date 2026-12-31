from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from app.api.deps import DbSession, Pagination
from app.api.v1.serializers import article_reads, assessment_items
from app.core.exceptions import NotFoundError
from app.core.timeutils import utc_now
from app.models.enums import PriceInterval
from app.models.market import Company
from app.repositories.entities import EntityRepository
from app.repositories.impact import ImpactRepository
from app.repositories.market import MarketRepository
from app.schemas.common import ErrorResponse, Page
from app.schemas.entities import (
    AliasRead,
    AssessmentItem,
    SectorBrief,
    SentimentTimeline,
    StockDetail,
    StockNewsItem,
    StockRead,
)
from app.schemas.market import StockPrices
from app.schemas.news import NewsArticleRead
from app.services.market_data.views import (
    bar_read,
    data_quality,
    load_performance,
    performance_read,
    quality_warnings,
)
from app.services.sentiment.aggregate import build_timeline

router = APIRouter(prefix="/stocks", tags=["Stocks"])
_404 = {404: {"model": ErrorResponse}}


def _indices(c: Company) -> list[str]:
    return [n for n, on in (("NIFTY50", c.in_nifty50), ("NIFTYBANK", c.in_niftybank), ("SENSEX", c.in_sensex)) if on]


def _stock(c: Company) -> StockRead:
    return StockRead(
        ticker=c.ticker, name=c.name, isin=c.isin, bse_code=c.bse_code, nse_industry=c.nse_industry,
        sector=SectorBrief(name=c.sector.name, slug=c.sector.slug) if c.sector else None,
        indices=_indices(c), is_active=c.is_active,
    )  # fmt: skip


async def _company_or_404(session: DbSession, ticker: str) -> Company:
    company = await EntityRepository(session).get_company(ticker)
    if company is None:
        raise NotFoundError(f"Stock '{ticker.upper()}' is not in the tracked universe")
    return company


@router.get(
    "",
    response_model=Page[StockRead],
    summary="Tracked stocks (NIFTY 50 + NIFTY Bank + SENSEX, each listed once)",
)
async def list_stocks(
    session: DbSession,
    pagination: Pagination,
    q: Annotated[str | None, Query(min_length=1, max_length=50, description="Search ticker or name")] = None,
    sector: Annotated[str | None, Query(description="Sector slug, e.g. `banking`")] = None,
    index: Annotated[Literal["NIFTY50", "NIFTYBANK", "SENSEX"] | None, Query(description="Only members of this index")] = None,
    include_inactive: Annotated[bool, Query(description="Include companies that left the universe")] = False,
) -> Page[StockRead]:
    rows, total = await EntityRepository(session).list_companies(
        offset=pagination.offset, limit=pagination.page_size, q=q, sector_slug=sector,
        index=index, include_inactive=include_inactive,
    )  # fmt: skip
    return Page.build([_stock(c) for c in rows], total, pagination)


@router.get("/{ticker}", response_model=StockDetail, summary="One stock with its aliases", responses=_404)
async def get_stock(ticker: str, session: DbSession) -> StockDetail:
    c = await _company_or_404(session, ticker)
    return StockDetail(
        **_stock(c).model_dump(),
        provider_symbol=c.provider_symbol,
        aliases=[AliasRead(alias=a.alias, alias_type=a.alias_type.value, is_ambiguous=a.is_ambiguous)
                 for a in sorted(c.aliases, key=lambda a: a.alias)],
    )  # fmt: skip


@router.get(
    "/{ticker}/news",
    response_model=Page[StockNewsItem],
    summary="News mentioning this stock, newest first",
    responses=_404,
)
async def stock_news(
    ticker: str,
    session: DbSession,
    pagination: Pagination,
    min_relevance: Annotated[float, Query(ge=0, le=1)] = 0.3,
    include_duplicates: bool = False,
) -> Page[StockNewsItem]:
    company = await _company_or_404(session, ticker)
    rows, total = await EntityRepository(session).articles_for_company(
        company.id, offset=pagination.offset, limit=pagination.page_size,
        min_relevance=min_relevance, include_duplicates=include_duplicates,
    )  # fmt: skip
    reads = await article_reads(session, [a for a, _ in rows])
    items = [
        StockNewsItem(
            **{name: getattr(read, name) for name in NewsArticleRead.model_fields},
            relevance=m.relevance_score,
            match_type=m.match_type,
        )
        for read, (_, m) in zip(reads, rows, strict=True)
    ]
    return Page.build(items, total, pagination)


@router.get(
    "/{ticker}/impact",
    response_model=Page[AssessmentItem],
    summary="Estimated impact of recent news on a stock",
    description="Each item is a rule-based *estimate* for one article (direct mention or via the "
    "stock's sector), newest first. `direction` is the expected effect, which can differ from the "
    "news tone shown in `sentiment`. Not a price forecast.",
    responses=_404,
)
async def stock_impact(
    ticker: str,
    session: DbSession,
    pagination: Pagination,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> Page[AssessmentItem]:
    company = await _company_or_404(session, ticker)
    since = utc_now() - timedelta(days=days)
    rows, total = await ImpactRepository(session).assessments_for_company(
        company.id, since=since, offset=pagination.offset, limit=pagination.page_size
    )
    return Page.build(await assessment_items(session, rows), total, pagination)


@router.get(
    "/{ticker}/prices",
    response_model=StockPrices,
    summary="Historical OHLCV prices and returns for a stock",
    description="Observed data from the stored bars (not an estimate). `data.status` says whether the "
    "newest bar is `delayed`, `stale`, `unavailable` or `synthetic`; free-provider data is never "
    "real-time. Partial (still-forming) bars are excluded unless `include_partial=true`. Daily bars "
    "carry `adj_close` (dividend/split adjusted) and a `performance` block of historical returns.",
    responses=_404,
)
async def stock_prices(
    ticker: str,
    request: Request,
    session: DbSession,
    interval: PriceInterval = PriceInterval.DAY_1,
    days: Annotated[int | None, Query(ge=1, le=3650, description="Window length; default depends on interval")] = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
    include_partial: bool = False,
) -> StockPrices:
    company = await _company_or_404(session, ticker)
    service = request.app.state.market_service
    provider = service.provider.name
    repo = MarketRepository(session)
    window = days or {PriceInterval.DAY_1: 365, PriceInterval.HOUR_1: 30, PriceInterval.MIN_15: 10}[interval]
    rows = await repo.bars(
        "stock", company.id, interval, provider, start=utc_now() - timedelta(days=window),
        include_partial=include_partial, limit=limit,
    )  # fmt: skip
    latest = await repo.latest_bar("stock", company.id, interval, provider, final_only=not include_partial)
    performance = None
    if interval is PriceInterval.DAY_1:
        performance = performance_read(await load_performance(repo, "stock", company.id, provider))
    return StockPrices(
        ticker=company.ticker, name=company.name, interval=interval,
        data=data_quality(service, latest, interval, quality_warnings(rows, interval, service.calendar)),
        count=len(rows),
        bars=[bar_read(r) for r in rows], performance=performance,
    )  # fmt: skip


@router.get(
    "/{ticker}/sentiment",
    response_model=SentimentTimeline,
    summary="Relevance-weighted news sentiment for a stock over time",
    description="Summarises what the *news said* (model-estimated tone), not price movement. "
    "Duplicate coverage is excluded; days are IST calendar days.",
    responses=_404,
)
async def stock_sentiment(
    ticker: str,
    session: DbSession,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    min_relevance: Annotated[float, Query(ge=0, le=1)] = 0.3,
) -> SentimentTimeline:
    company = await _company_or_404(session, ticker)
    since = utc_now() - timedelta(days=days)
    rows = await EntityRepository(session).sentiment_rows_for_company(company.id, since, min_relevance)
    return build_timeline(rows, subject_type="stock", subject=company.ticker, window_days=days,
                          min_relevance=min_relevance)  # fmt: skip

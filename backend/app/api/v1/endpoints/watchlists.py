from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, Pagination
from app.api.v1.serializers import article_reads
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.timeutils import utc_now
from app.models.user import Alert, Watchlist, WatchlistItem
from app.repositories.alerts import WatchlistRepository
from app.repositories.entities import EntityRepository
from app.schemas.common import ErrorResponse, Page
from app.schemas.news import NewsArticleRead
from app.schemas.watchlist import (
    WatchedSentiment,
    WatchlistCreate,
    WatchlistItemCreate,
    WatchlistItemRead,
    WatchlistRead,
    WatchlistSentiment,
    WatchlistUpdate,
)
from app.services.notifications.matching import sentiment_shift, weighted_avg
from app.services.notifications.types import Scope
from app.services.sentiment.aggregate import build_timeline

router = APIRouter(prefix="/watchlists", tags=["Watchlists"])
_ERR = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}


def _item(i: WatchlistItem) -> WatchlistItemRead:
    if i.company is not None:
        return WatchlistItemRead(
            id=i.id, kind="stock", ticker=i.company.ticker, name=i.company.name,
            sector=i.company.sector.slug if i.company.sector else None, created_at=i.created_at,
        )  # fmt: skip
    assert i.sector is not None
    return WatchlistItemRead(id=i.id, kind="sector", ticker=None, name=i.sector.name, sector=i.sector.slug,
                             created_at=i.created_at)  # fmt: skip


def _read(w: Watchlist) -> WatchlistRead:
    items = sorted(
        w.items, key=lambda i: (i.company is None, i.company.ticker if i.company else i.sector.name)
    )  # type: ignore[union-attr]
    return WatchlistRead(id=w.id, name=w.name, description=w.description, items=[_item(i) for i in items],
                         created_at=w.created_at)  # fmt: skip


async def _owned(session: DbSession, watchlist_id: int, user_id: int) -> Watchlist:
    w = await WatchlistRepository(session).get_for_user(watchlist_id, user_id)
    if w is None:
        raise NotFoundError("Watchlist not found")  # also returned for other users' lists
    return w


async def _add_targets(
    session: DbSession, w: Watchlist, tickers: list[str], sectors: list[str], max_items: int
) -> None:
    symbols = list(dict.fromkeys(t.upper() for t in tickers))
    companies = await WatchlistRepository(session).companies_by_ticker(symbols)
    sector_map = {
        key: sector
        for sector in (await EntityRepository(session).sectors() if sectors else [])
        for key in (sector.slug, sector.name.lower())
    }
    have_c = {i.company_id for i in w.items if i.company_id}
    have_s = {i.sector_id for i in w.items if i.sector_id}
    new: list[WatchlistItem] = []
    for raw in symbols:
        company = companies.get(raw)
        if company is None:
            raise AppError(
                422,
                "unknown_ticker",
                f"'{raw}' is not in the tracked universe (NIFTY 50, NIFTY Bank, SENSEX)",
            )
        if company.id not in have_c:
            have_c.add(company.id)
            new.append(WatchlistItem(watchlist_id=w.id, company_id=company.id, company=company))
    for raw in sectors:
        sector = sector_map.get(raw.lower())
        if sector is None:
            raise AppError(422, "unknown_sector", f"Unknown sector '{raw}'")
        if sector.id not in have_s:
            have_s.add(sector.id)
            new.append(WatchlistItem(watchlist_id=w.id, sector_id=sector.id, sector=sector))
    if len(w.items) + len(new) > max_items:
        raise AppError(422, "watchlist_full", f"A watchlist can hold at most {max_items} items")
    for item in new:
        session.add(item)
        w.items.append(item)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ConflictError(
            "watchlist_changed", "Watchlist changed concurrently. Reload and retry."
        ) from exc


async def _save_watchlist(session: DbSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ConflictError(
            "watchlist_exists", "A watchlist with that name already exists"
        ) from exc


@router.post(
    "",
    response_model=WatchlistRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a watchlist (optionally with stocks and sectors)",
    responses={
        401: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def create_watchlist(
    body: WatchlistCreate, request: Request, session: DbSession, user: CurrentUser
) -> WatchlistRead:
    settings = request.app.state.settings
    repo = WatchlistRepository(session)
    if await repo.count_for_user(user.id) >= settings.max_watchlists_per_user:
        raise AppError(
            422,
            "too_many_watchlists",
            f"At most {settings.max_watchlists_per_user} watchlists per user",
        )
    if await repo.by_name(user.id, body.name):
        raise ConflictError("watchlist_exists", f"You already have a watchlist named '{body.name}'")
    w = Watchlist(user_id=user.id, name=body.name, description=body.description)
    w.items = []
    session.add(w)
    await _save_watchlist(session)
    await _add_targets(session, w, body.tickers, body.sectors, settings.max_items_per_watchlist)
    return _read(w)


@router.get("", response_model=list[WatchlistRead], summary="Your watchlists", responses=_ERR)
async def list_watchlists(session: DbSession, user: CurrentUser) -> list[WatchlistRead]:
    return [_read(w) for w in await WatchlistRepository(session).list_for_user(user.id)]


@router.get(
    "/{watchlist_id}", response_model=WatchlistRead, summary="One watchlist", responses=_ERR
)
async def get_watchlist(watchlist_id: int, session: DbSession, user: CurrentUser) -> WatchlistRead:
    return _read(await _owned(session, watchlist_id, user.id))


@router.patch(
    "/{watchlist_id}",
    response_model=WatchlistRead,
    summary="Rename or describe a watchlist",
    responses=_ERR,
)
async def update_watchlist(
    watchlist_id: int, body: WatchlistUpdate, session: DbSession, user: CurrentUser
) -> WatchlistRead:
    w = await _owned(session, watchlist_id, user.id)
    if body.name is not None:
        name = " ".join(body.name.split())
        other = await WatchlistRepository(session).by_name(user.id, name)
        if other is not None and other.id != w.id:
            raise ConflictError("watchlist_exists", f"You already have a watchlist named '{name}'")
        w.name = name
    if "description" in body.model_fields_set:
        w.description = body.description
    await _save_watchlist(session)
    return _read(w)


@router.delete(
    "/{watchlist_id}",
    status_code=204,
    summary="Delete a watchlist and the alert rules tied to it",
    responses=_ERR,
)
async def delete_watchlist(watchlist_id: int, session: DbSession, user: CurrentUser) -> Response:
    w = await _owned(session, watchlist_id, user.id)
    await session.execute(delete(Alert).where(Alert.watchlist_id == w.id))
    await session.delete(w)
    return Response(status_code=204)


@router.post(
    "/{watchlist_id}/items",
    response_model=WatchlistRead,
    status_code=201,
    summary="Add a stock (`ticker`) or a sector (`sector`) to a watchlist",
    responses={**_ERR, 422: {"model": ErrorResponse}},
)
async def add_item(
    watchlist_id: int,
    body: WatchlistItemCreate,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> WatchlistRead:
    w = await _owned(session, watchlist_id, user.id)
    await _add_targets(
        session, w, [body.ticker] if body.ticker else [], [body.sector] if body.sector else [],
        request.app.state.settings.max_items_per_watchlist,
    )  # fmt: skip
    return _read(w)


@router.delete(
    "/{watchlist_id}/items/{item_id}",
    response_model=WatchlistRead,
    summary="Remove an item",
    responses=_ERR,
)
async def remove_item(
    watchlist_id: int, item_id: int, session: DbSession, user: CurrentUser
) -> WatchlistRead:
    w = await _owned(session, watchlist_id, user.id)
    item = next((i for i in w.items if i.id == item_id), None)
    if item is None:
        raise NotFoundError("Item not found in this watchlist")
    w.items.remove(item)
    await session.delete(item)
    await session.flush()
    return _read(w)


@router.get(
    "/{watchlist_id}/news",
    response_model=Page[NewsArticleRead],
    summary="News about the stocks and sectors on a watchlist, newest first",
    description="Articles that mention a watched stock (relevance at or above `min_relevance`) or are tagged "
    "with a watched sector. Duplicate coverage is hidden; bundled sample fixtures are hidden unless requested.",
    responses=_ERR,
)
async def watchlist_news(
    watchlist_id: int,
    request: Request,
    session: DbSession,
    user: CurrentUser,
    pagination: Pagination,
    min_relevance: Annotated[float | None, Query(ge=0, le=1)] = None,
    include_sample: bool = False,
) -> Page[NewsArticleRead]:
    s = request.app.state.settings
    w = await _owned(session, watchlist_id, user.id)
    articles, total = await WatchlistRepository(session).articles_for_scope(
        [i.company_id for i in w.items if i.company_id], [i.sector_id for i in w.items if i.sector_id],
        min_relevance=s.alert_min_company_relevance if min_relevance is None else min_relevance,
        min_sector_score=s.alert_min_sector_score, offset=pagination.offset, limit=pagination.page_size,
        include_sample=include_sample,
    )  # fmt: skip
    return Page.build(await article_reads(session, articles), total, pagination)


@router.get(
    "/{watchlist_id}/sentiment",
    response_model=WatchlistSentiment,
    summary="Historical news sentiment for every item, with recent change flagged",
    description="Each item gets a daily sentiment timeline plus a comparison of the recent window with the "
    "baseline before it. This is the tone of coverage, not a price signal, and a change is only reported "
    "when both periods have enough articles.",
    responses=_ERR,
)
async def watchlist_sentiment(
    watchlist_id: int,
    request: Request,
    session: DbSession,
    user: CurrentUser,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    threshold: Annotated[
        float | None, Query(gt=0, le=200, description="Points; default from settings")
    ] = None,
    include_sample: bool = False,
) -> WatchlistSentiment:
    s = request.app.state.settings
    w = await _owned(session, watchlist_id, user.id)
    now = utc_now()
    boundary = now - timedelta(hours=s.alert_sentiment_window_hours)
    baseline_start = boundary - timedelta(days=s.alert_sentiment_baseline_days)
    since = min(now - timedelta(days=days), baseline_start)
    limit = threshold or s.alert_default_sentiment_change
    out: list[WatchedSentiment] = []
    scope = Scope(
        frozenset(i.company_id for i in w.items if i.company_id),
        frozenset(i.sector_id for i in w.items if i.sector_id),
    )
    history = await WatchlistRepository(session).sentiment_rows(
        scope,
        since,
        now,
        min_company=s.alert_min_company_relevance,
        min_sector=s.alert_min_sector_score,
        include_sample=include_sample,
    )
    for item in sorted(w.items, key=lambda i: (i.company is None, i.id)):
        if item.company is not None:
            subject, kind = item.company.ticker, "stock"
            rows = history.get(("company", item.company.id), [])
            min_rel = s.alert_min_company_relevance
        else:
            assert item.sector is not None
            subject, kind = item.sector.name, "sector"
            rows = history.get(("sector", item.sector.id), [])
            min_rel = s.alert_min_sector_score
        in_window = [r for r in rows if r[0] >= now - timedelta(days=days)]
        timeline = build_timeline(
            in_window, subject_type=kind, subject=subject, window_days=days, min_relevance=min_rel
        )
        recent = [r for r in rows if r[0] >= boundary]
        base = [r for r in rows if baseline_start <= r[0] < boundary]
        recent_avg, recent_count = weighted_avg(recent)
        base_avg, base_count = weighted_avg(base)
        shift = sentiment_shift(recent, base, min_current=s.alert_sentiment_min_current,
                                min_baseline=s.alert_sentiment_min_baseline)  # fmt: skip
        out.append(
            WatchedSentiment(
                kind=kind, subject=subject, timeline=timeline,  # type: ignore[arg-type]
                recent_avg_score=round(recent_avg, 1) if recent_avg is not None else None, recent_articles=recent_count,
                baseline_avg_score=round(base_avg, 1) if base_avg is not None else None, baseline_articles=base_count,
                change=float(shift["change"]) if shift else None,
                flagged=bool(shift and abs(float(shift["change"])) >= limit),
            )
        )  # fmt: skip
    return WatchlistSentiment(
        watchlist_id=w.id, days=days, recent_window_hours=s.alert_sentiment_window_hours,
        baseline_days=s.alert_sentiment_baseline_days, threshold=limit, items=out, include_sample=include_sample,
    )  # fmt: skip

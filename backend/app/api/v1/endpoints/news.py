from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from app.api.deps import CurrentSuperuser, DbSession, Pagination
from app.core.exceptions import AppError, NotFoundError
from app.models.enums import SentimentLabel
from app.repositories.news import NewsRepository, SortField
from app.repositories.sentiment import SentimentRepository
from app.schemas.common import ErrorResponse, Page
from app.schemas.news import (
    IngestRequest,
    IngestResult,
    NewsArticleDetail,
    NewsArticleRead,
    NewsSourceRead,
)
from app.schemas.sentiment import SentimentDetail, SentimentSummary

router = APIRouter(prefix="/news", tags=["News"])


def _require_aware(value: datetime | None, name: str) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise AppError(
            422, "naive_datetime", f"{name} must include a timezone, e.g. 2026-12-01T00:00:00Z"
        )
    return value


@router.get("", response_model=Page[NewsArticleRead], summary="List news articles")
async def list_news(
    session: DbSession,
    pagination: Pagination,
    source: Annotated[str | None, Query(description="Source slug, e.g. `rbi`")] = None,
    q: Annotated[str | None, Query(min_length=2, max_length=100, description="Search title and summary")] = None,
    published_from: Annotated[datetime | None, Query(description="Inclusive, timezone-aware")] = None,
    published_to: Annotated[datetime | None, Query(description="Inclusive, timezone-aware")] = None,
    include_duplicates: Annotated[bool, Query(description="Include articles linked to earlier coverage")] = False,
    include_sample: Annotated[bool, Query(description="Include synthetic sample fixtures")] = True,
    sentiment: Annotated[SentimentLabel | None, Query(description="Only articles with this sentiment label")] = None,
    sort_by: SortField = "published_at",
    order: Literal["desc", "asc"] = "desc",
) -> Page[NewsArticleRead]:
    rows, total = await NewsRepository(session).search(
        offset=pagination.offset,
        limit=pagination.page_size,
        sort_by=sort_by,
        descending=order == "desc",
        source_slug=source,
        q=q,
        published_from=_require_aware(published_from, "published_from"),
        published_to=_require_aware(published_to, "published_to"),
        include_duplicates=include_duplicates,
        include_sample=include_sample,
        sentiment=sentiment,
    )
    current = await SentimentRepository(session).current_sentiments([r.id for r in rows])
    items = []
    for row in rows:
        item = NewsArticleRead.model_validate(row)
        if row.id in current:
            item.sentiment = SentimentSummary.from_rows(*current[row.id])
        items.append(item)
    return Page.build(items, total, pagination)


@router.get("/sources", response_model=list[NewsSourceRead], summary="News sources and their fetch health")
async def list_sources(session: DbSession) -> list[NewsSourceRead]:
    sources = await NewsRepository(session).list_sources()
    return [NewsSourceRead.model_validate(s) for s in sources]


@router.get(
    "/{article_id}",
    response_model=NewsArticleDetail,
    summary="Get one article",
    responses={404: {"model": ErrorResponse}},
)
async def get_news(article_id: int, session: DbSession) -> NewsArticleDetail:
    article = await NewsRepository(session).get_with_source(article_id)
    if article is None:
        raise NotFoundError("News article not found")
    detail = NewsArticleDetail.model_validate(article)
    current = await SentimentRepository(session).current_sentiments([article.id])
    if article.id in current:
        detail.sentiment = SentimentDetail.from_rows(*current[article.id])
    return detail


@router.post(
    "/ingest",
    response_model=list[IngestResult],
    summary="Fetch news now (superuser)",
    description="Runs ingestion synchronously; GDELT requests are throttled so this can take several seconds.",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def ingest_now(
    body: IngestRequest, request: Request, session: DbSession, _: CurrentSuperuser
) -> list[IngestResult]:
    since = _require_aware(body.since, "since")
    until = _require_aware(body.until, "until")
    stats = await request.app.state.ingestion_service.ingest_sources(
        session, body.sources, since=since, until=until
    )
    return [IngestResult.model_validate(s, from_attributes=True) for s in stats]

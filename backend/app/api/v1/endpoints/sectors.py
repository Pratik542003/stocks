from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DbSession, Pagination
from app.api.v1.serializers import assessment_items
from app.core.exceptions import NotFoundError
from app.core.timeutils import utc_now
from app.repositories.entities import EntityRepository
from app.repositories.impact import ImpactRepository
from app.schemas.common import ErrorResponse, Page
from app.schemas.entities import AssessmentItem, SectorRead, SentimentTimeline
from app.services.sentiment.aggregate import build_timeline

router = APIRouter(prefix="/sectors", tags=["Sectors"])


@router.get(
    "",
    response_model=list[SectorRead],
    summary="Sectors (the 16 tracked sectors plus 3 needed for index members)",
)
async def list_sectors(session: DbSession) -> list[SectorRead]:
    repo = EntityRepository(session)
    companies = await repo.sector_company_counts()
    articles = await repo.sector_article_counts()
    return [
        SectorRead(
            name=s.name, slug=s.slug, description=s.description, index_symbol=s.index_symbol,
            company_count=companies.get(s.id, 0), article_count=articles.get(s.id, 0),
        )
        for s in await repo.sectors()
    ]  # fmt: skip


@router.get(
    "/{sector}/sentiment",
    response_model=SentimentTimeline,
    summary="Relevance-weighted news sentiment for a sector over time",
    description="`sector` is the slug (e.g. `banking`) or exact name. Summarises what the news said, "
    "not price movement; duplicate coverage is excluded; days are IST calendar days.",
    responses={404: {"model": ErrorResponse}},
)
async def sector_sentiment(
    sector: str,
    session: DbSession,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    min_score: Annotated[float, Query(ge=0, le=1, description="Minimum sector tag score")] = 0.3,
) -> SentimentTimeline:
    repo = EntityRepository(session)
    found = await repo.get_sector(sector)
    if found is None:
        raise NotFoundError(f"Unknown sector '{sector}'")
    rows = await repo.sentiment_rows_for_sector(found.id, utc_now() - timedelta(days=days), min_score)
    return build_timeline(rows, subject_type="sector", subject=found.name, window_days=days,
                          min_relevance=min_score)  # fmt: skip


@router.get(
    "/{sector}/impact",
    response_model=Page[AssessmentItem],
    summary="Estimated impact of recent news on a sector",
    description="Sector-level rule-based *estimates*, newest first. `direction` is the expected effect, "
    "which can differ from the news tone in `sentiment`. Not a forecast.",
    responses={404: {"model": ErrorResponse}},
)
async def sector_impact(
    sector: str,
    session: DbSession,
    pagination: Pagination,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> Page[AssessmentItem]:
    found = await EntityRepository(session).get_sector(sector)
    if found is None:
        raise NotFoundError(f"Unknown sector '{sector}'")
    rows, total = await ImpactRepository(session).assessments_for_sector(
        found.id, since=utc_now() - timedelta(days=days), offset=pagination.offset, limit=pagination.page_size
    )
    return Page.build(await assessment_items(session, rows), total, pagination)

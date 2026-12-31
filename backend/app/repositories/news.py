from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.orm import joinedload

from app.models.analysis import ModelVersion, SentimentResult
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.enums import SentimentLabel
from app.models.market import Company, Sector
from app.models.news import NewsArticle, NewsSource
from app.repositories.base import BaseRepository

SortField = Literal["published_at", "fetched_at", "sentiment_score", "impact_score"]
_CHUNK = 500


class NewsRepository(BaseRepository[NewsArticle]):
    model = NewsArticle

    async def existing_url_hashes(self, hashes: Sequence[str]) -> set[str]:
        found: set[str] = set()
        for i in range(0, len(hashes), _CHUNK):
            chunk = list(hashes[i : i + _CHUNK])
            rows = await self.session.scalars(
                select(NewsArticle.url_hash).where(NewsArticle.url_hash.in_(chunk))
            )
            found.update(rows.all())
        return found

    async def dedup_candidates(
        self, start: datetime, end: datetime
    ) -> Sequence[tuple[int, str, str, datetime, int | None]]:
        """(id, title, title_hash, published_at, duplicate_of_id) of stored articles in range."""
        result = await self.session.execute(
            select(
                NewsArticle.id,
                NewsArticle.title,
                NewsArticle.title_hash,
                NewsArticle.published_at,
                NewsArticle.duplicate_of_id,
            ).where(NewsArticle.published_at.between(start, end))
        )
        return [tuple(row) for row in result.all()]  # type: ignore[misc]

    async def list_sources(self, *, active_only: bool = False) -> Sequence[NewsSource]:
        stmt = select(NewsSource).order_by(NewsSource.id)
        if active_only:
            stmt = stmt.where(NewsSource.is_active.is_(True))
        return (await self.session.scalars(stmt)).all()

    async def get_sources_by_slugs(self, slugs: Sequence[str]) -> Sequence[NewsSource]:
        stmt = select(NewsSource).where(NewsSource.slug.in_(slugs)).order_by(NewsSource.id)
        return (await self.session.scalars(stmt)).all()

    async def get_with_source(self, article_id: int) -> NewsArticle | None:
        stmt = (
            select(NewsArticle)
            .options(joinedload(NewsArticle.source))
            .where(NewsArticle.id == article_id)
        )
        return (await self.session.scalars(stmt)).one_or_none()

    def _filtered(
        self,
        *,
        source_slug: str | None,
        q: str | None,
        published_from: datetime | None,
        published_to: datetime | None,
        include_duplicates: bool,
        include_sample: bool,
        sentiment: SentimentLabel | None,
        ticker: str | None = None,
        sector_slug: str | None = None,
        min_relevance: float = 0.3,
    ) -> tuple[Select[tuple[NewsArticle]], Any]:
        # Sentiment from the single active model version (at most one row per article).
        current = (
            select(
                SentimentResult.article_id.label("article_id"),
                SentimentResult.label.label("label"),
                SentimentResult.sentiment_score.label("sentiment_score"),
                SentimentResult.impact_score.label("impact_score"),
            )
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(ModelVersion.is_active.is_(True), ModelVersion.task == "sentiment")
            .subquery()
        )
        stmt = (
            select(NewsArticle)
            .join(NewsArticle.source)
            .outerjoin(current, current.c.article_id == NewsArticle.id)
        )
        if sentiment:
            stmt = stmt.where(current.c.label == sentiment)
        if ticker:
            stmt = stmt.where(
                exists().where(
                    ArticleCompanyMention.article_id == NewsArticle.id,
                    ArticleCompanyMention.relevance_score >= min_relevance,
                    ArticleCompanyMention.company_id
                    == select(Company.id).where(Company.ticker == ticker.upper()).scalar_subquery(),
                )
            )
        if sector_slug:
            stmt = stmt.where(
                exists().where(
                    ArticleSectorTag.article_id == NewsArticle.id,
                    ArticleSectorTag.score >= min_relevance,
                    ArticleSectorTag.sector_id
                    == select(Sector.id).where(Sector.slug == sector_slug.lower()).scalar_subquery(),
                )
            )
        if source_slug:
            stmt = stmt.where(NewsSource.slug == source_slug)
        if q:
            stmt = stmt.where(
                or_(
                    NewsArticle.title.icontains(q, autoescape=True),
                    NewsArticle.summary.icontains(q, autoescape=True),
                )
            )
        if published_from:
            stmt = stmt.where(NewsArticle.published_at >= published_from)
        if published_to:
            stmt = stmt.where(NewsArticle.published_at <= published_to)
        if not include_duplicates:
            stmt = stmt.where(NewsArticle.duplicate_of_id.is_(None))
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        return stmt, current

    async def search(
        self,
        *,
        offset: int,
        limit: int,
        sort_by: SortField = "published_at",
        descending: bool = True,
        source_slug: str | None = None,
        q: str | None = None,
        published_from: datetime | None = None,
        published_to: datetime | None = None,
        include_duplicates: bool = False,
        include_sample: bool = True,
        sentiment: SentimentLabel | None = None,
        ticker: str | None = None,
        sector_slug: str | None = None,
        min_relevance: float = 0.3,
    ) -> tuple[Sequence[NewsArticle], int]:
        base, current = self._filtered(
            source_slug=source_slug,
            q=q,
            published_from=published_from,
            published_to=published_to,
            include_duplicates=include_duplicates,
            include_sample=include_sample,
            sentiment=sentiment,
            ticker=ticker,
            sector_slug=sector_slug,
            min_relevance=min_relevance,
        )
        total = await self.session.scalar(select(func.count()).select_from(base.subquery()))
        if sort_by in ("sentiment_score", "impact_score"):
            column = current.c[sort_by]
            order = column.desc().nulls_last() if descending else column.asc().nulls_last()
        else:
            column = getattr(NewsArticle, sort_by)
            order = column.desc() if descending else column.asc()
        stmt = (
            base.options(joinedload(NewsArticle.source))
            .order_by(order, NewsArticle.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all(), total or 0

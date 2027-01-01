from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.analysis import EventClassification, ModelVersion, SentimentResult
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.enums import SentimentLabel
from app.models.market import Company, Sector
from app.models.news import NewsArticle

SECTOR_WEIGHT_IN_RELEVANCE = 0.8  # a sector-only match counts for less than a named company


class EntityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---- detector inputs ----

    async def active_companies(self) -> Sequence[Company]:
        stmt = select(Company).where(Company.is_active.is_(True)).order_by(Company.id)
        return (await self.session.scalars(stmt)).all()

    async def sectors(self) -> Sequence[Sector]:
        return (await self.session.scalars(select(Sector).order_by(Sector.id))).all()

    async def pending_articles(self, model_version_id: int, limit: int) -> Sequence[NewsArticle]:
        stmt = (
            select(NewsArticle)
            .where(
                or_(
                    NewsArticle.entities_model_version_id.is_(None),
                    NewsArticle.entities_model_version_id != model_version_id,
                )
            )
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

    async def count_pending(self, model_version_id: int) -> int:
        stmt = select(func.count(NewsArticle.id)).where(
            or_(
                NewsArticle.entities_model_version_id.is_(None),
                NewsArticle.entities_model_version_id != model_version_id,
            )
        )
        return await self.session.scalar(stmt) or 0

    async def delete_for_articles(self, article_ids: Sequence[int]) -> None:
        ids = list(article_ids)
        await self.session.execute(delete(ArticleCompanyMention).where(ArticleCompanyMention.article_id.in_(ids)))
        await self.session.execute(delete(ArticleSectorTag).where(ArticleSectorTag.article_id.in_(ids)))

    # ---- reads ----

    async def universe_relevance(self, article_ids: Sequence[int]) -> dict[int, float]:
        """Relevance (0..1) to the tracked universe, only for articles where something was found.

        An article with no detected company or sector gets no entry: "nothing found" is not
        evidence of irrelevance (macro news names no company), so the scoring factor stays unknown.
        """
        ids = list(article_ids)
        if not ids:
            return {}
        company = dict(
            (
                await self.session.execute(
                    select(ArticleCompanyMention.article_id, func.max(ArticleCompanyMention.relevance_score))
                    .where(ArticleCompanyMention.article_id.in_(ids))
                    .group_by(ArticleCompanyMention.article_id)
                )
            ).all()
        )
        sector = dict(
            (
                await self.session.execute(
                    select(ArticleSectorTag.article_id, func.max(ArticleSectorTag.score))
                    .where(ArticleSectorTag.article_id.in_(ids))
                    .group_by(ArticleSectorTag.article_id)
                )
            ).all()
        )
        return {
            i: max(company.get(i, 0.0), SECTOR_WEIGHT_IN_RELEVANCE * sector.get(i, 0.0))
            for i in set(company) | set(sector)
        }

    async def mentions_for_articles(
        self, article_ids: Sequence[int]
    ) -> dict[int, list[ArticleCompanyMention]]:
        out: dict[int, list[ArticleCompanyMention]] = {}
        if not article_ids:
            return out
        stmt = (
            select(ArticleCompanyMention)
            .where(ArticleCompanyMention.article_id.in_(list(article_ids)))
            .order_by(ArticleCompanyMention.relevance_score.desc())
        )
        for m in (await self.session.scalars(stmt)).all():
            out.setdefault(m.article_id, []).append(m)
        return out

    async def sector_tags_for_articles(
        self, article_ids: Sequence[int]
    ) -> dict[int, list[ArticleSectorTag]]:
        out: dict[int, list[ArticleSectorTag]] = {}
        if not article_ids:
            return out
        stmt = (
            select(ArticleSectorTag)
            .where(ArticleSectorTag.article_id.in_(list(article_ids)))
            .order_by(ArticleSectorTag.score.desc())
        )
        for t in (await self.session.scalars(stmt)).all():
            out.setdefault(t.article_id, []).append(t)
        return out

    async def list_companies(
        self,
        *,
        offset: int,
        limit: int,
        q: str | None,
        sector_slug: str | None,
        index: str | None,
        include_inactive: bool,
    ) -> tuple[Sequence[Company], int]:
        stmt = select(Company).outerjoin(Sector, Company.sector_id == Sector.id)
        if not include_inactive:
            stmt = stmt.where(Company.is_active.is_(True))
        if q:
            stmt = stmt.where(or_(Company.ticker.icontains(q, autoescape=True), Company.name.icontains(q, autoescape=True)))
        if sector_slug:
            stmt = stmt.where(Sector.slug == sector_slug)
        flag = {"NIFTY50": Company.in_nifty50, "NIFTYBANK": Company.in_niftybank, "SENSEX": Company.in_sensex}.get(index or "")
        if flag is not None:
            stmt = stmt.where(flag.is_(True))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await self.session.scalars(stmt.order_by(Company.ticker).offset(offset).limit(limit))).all()
        return rows, total

    async def get_company(self, ticker: str) -> Company | None:
        stmt = select(Company).where(Company.ticker == ticker.upper())
        return (await self.session.scalars(stmt)).one_or_none()

    async def get_sector(self, slug_or_name: str) -> Sector | None:
        stmt = select(Sector).where(or_(Sector.slug == slug_or_name.lower(), Sector.name == slug_or_name))
        return (await self.session.scalars(stmt)).one_or_none()

    async def sector_company_counts(self) -> dict[int, int]:
        stmt = (
            select(Company.sector_id, func.count())
            .where(Company.is_active.is_(True), Company.sector_id.is_not(None))
            .group_by(Company.sector_id)
        )
        return {sid: n for sid, n in (await self.session.execute(stmt)).all()}

    async def sector_article_counts(self) -> dict[int, int]:
        stmt = select(ArticleSectorTag.sector_id, func.count()).group_by(ArticleSectorTag.sector_id)
        return {sid: n for sid, n in (await self.session.execute(stmt)).all()}

    async def articles_for_company(
        self, company_id: int, *, offset: int, limit: int, min_relevance: float, include_duplicates: bool
    ) -> tuple[Sequence[tuple[NewsArticle, ArticleCompanyMention]], int]:
        stmt = (
            select(NewsArticle, ArticleCompanyMention)
            .options(joinedload(NewsArticle.source))
            .join(ArticleCompanyMention, ArticleCompanyMention.article_id == NewsArticle.id)
            .where(ArticleCompanyMention.company_id == company_id,
                   ArticleCompanyMention.relevance_score >= min_relevance)
        )  # fmt: skip
        if not include_duplicates:
            stmt = stmt.where(NewsArticle.duplicate_of_id.is_(None))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (
            await self.session.execute(
                stmt.order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc()).offset(offset).limit(limit)
            )
        ).all()
        return [(a, m) for a, m in rows], total

    async def sentiment_rows_for_company(
        self, company_id: int, since: datetime, min_relevance: float, *, include_sample: bool = True
    ) -> list[tuple[datetime, float, SentimentLabel, float, float | None]]:
        """(published_at, relevance, label, confidence, sentiment_score) for non-duplicate articles."""
        stmt = (
            select(NewsArticle.published_at, ArticleCompanyMention.relevance_score, SentimentResult.label,
                   SentimentResult.confidence, SentimentResult.sentiment_score)
            .join(ArticleCompanyMention, ArticleCompanyMention.article_id == NewsArticle.id)
            .join(SentimentResult, SentimentResult.article_id == NewsArticle.id)
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(ArticleCompanyMention.company_id == company_id,
                   ArticleCompanyMention.relevance_score >= min_relevance,
                   NewsArticle.published_at >= since, NewsArticle.duplicate_of_id.is_(None),
                   ModelVersion.is_active.is_(True), ModelVersion.task == "sentiment")
        )  # fmt: skip
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        return [tuple(r) for r in (await self.session.execute(stmt)).all()]  # type: ignore[misc]

    async def sentiment_rows_for_market(
        self, since: datetime, *, include_sample: bool = False
    ) -> list[tuple[datetime, float, SentimentLabel, float, float | None]]:
        """Scored, non-duplicate articles that touch the tracked universe or have a classified
        event (so unrelated world news is excluded). Every article carries equal weight."""
        touches_company = select(ArticleCompanyMention.id).where(ArticleCompanyMention.article_id == NewsArticle.id)
        touches_sector = select(ArticleSectorTag.id).where(ArticleSectorTag.article_id == NewsArticle.id)
        has_event = select(EventClassification.id).where(EventClassification.article_id == NewsArticle.id)
        stmt = (
            select(NewsArticle.published_at, SentimentResult.label, SentimentResult.confidence,
                   SentimentResult.sentiment_score)
            .join(SentimentResult, SentimentResult.article_id == NewsArticle.id)
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(NewsArticle.published_at >= since, NewsArticle.duplicate_of_id.is_(None),
                   ModelVersion.is_active.is_(True), ModelVersion.task == "sentiment",
                   or_(touches_company.exists(), touches_sector.exists(), has_event.exists()))
        )  # fmt: skip
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        return [(r[0], 1.0, r[1], r[2], r[3]) for r in (await self.session.execute(stmt)).all()]

    async def sentiment_rows_for_sector(
        self, sector_id: int, since: datetime, min_score: float, *, include_sample: bool = True
    ) -> list[tuple[datetime, float, SentimentLabel, float, float | None]]:
        stmt = (
            select(NewsArticle.published_at, ArticleSectorTag.score, SentimentResult.label,
                   SentimentResult.confidence, SentimentResult.sentiment_score)
            .join(ArticleSectorTag, ArticleSectorTag.article_id == NewsArticle.id)
            .join(SentimentResult, SentimentResult.article_id == NewsArticle.id)
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(ArticleSectorTag.sector_id == sector_id, ArticleSectorTag.score >= min_score,
                   NewsArticle.published_at >= since, NewsArticle.duplicate_of_id.is_(None),
                   ModelVersion.is_active.is_(True), ModelVersion.task == "sentiment")
        )  # fmt: skip
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        return [tuple(r) for r in (await self.session.execute(stmt)).all()]  # type: ignore[misc]

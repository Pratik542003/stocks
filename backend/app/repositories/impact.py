from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.analysis import (
    EventClassification,
    ModelVersion,
    SentimentResult,
    StockImpactAssessment,
)
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.enums import EventType
from app.models.news import NewsArticle, NewsSource
from app.services.impact.events import EVENTS

IMPORTANCE_CONFIDENCE_FLOOR = 0.6  # event_importance = importance x (floor + (1 - floor) x confidence)


class ImpactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---- batch selection ----

    async def pending_events(self, model_version_id: int, limit: int) -> list[tuple[NewsArticle, str, float]]:
        stmt = (
            select(NewsArticle, NewsSource.slug, NewsSource.credibility_score)
            .join(NewsSource, NewsSource.id == NewsArticle.source_id)
            .where(or_(NewsArticle.events_model_version_id.is_(None), NewsArticle.events_model_version_id != model_version_id))
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
            .limit(limit)
        )
        return [(a, s, c) for a, s, c in (await self.session.execute(stmt)).all()]

    async def count_pending_events(self, model_version_id: int) -> int:
        stmt = select(func.count(NewsArticle.id)).where(
            or_(NewsArticle.events_model_version_id.is_(None), NewsArticle.events_model_version_id != model_version_id)
        )
        return await self.session.scalar(stmt) or 0

    @staticmethod
    def _impact_stale(model_version_id: int):  # type: ignore[no-untyped-def]
        """Impact is missing, from another engine version, or older than the events/entities it used."""
        return or_(
            NewsArticle.impact_model_version_id.is_(None),
            NewsArticle.impact_model_version_id != model_version_id,
            NewsArticle.impact_analyzed_at < NewsArticle.events_analyzed_at,
            NewsArticle.impact_analyzed_at < NewsArticle.entities_analyzed_at,
        )

    async def pending_impact(self, model_version_id: int, limit: int) -> list[tuple[NewsArticle, str, float]]:
        """Articles whose events are classified but whose impact is missing or stale."""
        stmt = (
            select(NewsArticle, NewsSource.slug, NewsSource.credibility_score)
            .join(NewsSource, NewsSource.id == NewsArticle.source_id)
            .where(NewsArticle.events_model_version_id.is_not(None), self._impact_stale(model_version_id))
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
            .limit(limit)
        )
        return [(a, s, c) for a, s, c in (await self.session.execute(stmt)).all()]

    async def recent_with_events(self, limit: int) -> list[tuple[NewsArticle, str, float]]:
        """Newest articles whose events are classified, regardless of impact version (for `redo`)."""
        stmt = (
            select(NewsArticle, NewsSource.slug, NewsSource.credibility_score)
            .join(NewsSource, NewsSource.id == NewsArticle.source_id)
            .where(NewsArticle.events_model_version_id.is_not(None))
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
            .limit(limit)
        )
        return [(a, s, c) for a, s, c in (await self.session.execute(stmt)).all()]

    async def count_pending_impact(self, model_version_id: int) -> int:
        stmt = select(func.count(NewsArticle.id)).where(
            NewsArticle.events_model_version_id.is_not(None), self._impact_stale(model_version_id)
        )
        return await self.session.scalar(stmt) or 0

    async def delete_events(self, article_ids: Sequence[int]) -> None:
        await self.session.execute(delete(EventClassification).where(EventClassification.article_id.in_(list(article_ids))))

    async def delete_impacts(self, article_ids: Sequence[int]) -> None:
        await self.session.execute(delete(StockImpactAssessment).where(StockImpactAssessment.article_id.in_(list(article_ids))))

    # ---- engine inputs ----

    async def events_for(self, article_ids: Sequence[int]) -> dict[int, list[EventClassification]]:
        out: dict[int, list[EventClassification]] = {}
        if not article_ids:
            return out
        stmt = (
            select(EventClassification)
            .where(EventClassification.article_id.in_(list(article_ids)))
            .order_by(EventClassification.confidence.desc())
        )
        for e in (await self.session.scalars(stmt)).all():
            out.setdefault(e.article_id, []).append(e)
        return out

    async def mentions_for(self, article_ids: Sequence[int]) -> dict[int, list[ArticleCompanyMention]]:
        out: dict[int, list[ArticleCompanyMention]] = {}
        if not article_ids:
            return out
        stmt = select(ArticleCompanyMention).where(ArticleCompanyMention.article_id.in_(list(article_ids)))
        for m in (await self.session.scalars(stmt)).all():
            out.setdefault(m.article_id, []).append(m)
        return out

    async def sector_tags_for(self, article_ids: Sequence[int]) -> dict[int, dict[str, float]]:
        out: dict[int, dict[str, float]] = {}
        if not article_ids:
            return out
        stmt = select(ArticleSectorTag).where(ArticleSectorTag.article_id.in_(list(article_ids)))
        for t in (await self.session.scalars(stmt)).all():
            out.setdefault(t.article_id, {})[t.sector.name] = t.score
        return out

    async def sentiment_for(self, article_ids: Sequence[int]) -> dict[int, SentimentResult]:
        if not article_ids:
            return {}
        stmt = (
            select(SentimentResult)
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(SentimentResult.article_id.in_(list(article_ids)), ModelVersion.is_active.is_(True), ModelVersion.task == "sentiment")
        )
        return {r.article_id: r for r in (await self.session.scalars(stmt)).all()}

    async def event_importance(self, article_ids: Sequence[int]) -> dict[int, float]:
        """Importance (0..1) of each article's primary event, for the scoring factor.

        Articles with no recognised event are omitted: "unknown", not "unimportant"."""
        ids = list(article_ids)
        if not ids:
            return {}
        stmt = select(EventClassification).where(
            EventClassification.article_id.in_(ids), EventClassification.is_primary.is_(True),
            EventClassification.event_type != EventType.OTHER,
        )  # fmt: skip
        out: dict[int, float] = {}
        for e in (await self.session.scalars(stmt)).all():
            definition = EVENTS.get(e.event_type)
            if definition:
                out[e.article_id] = round(
                    definition.importance * (IMPORTANCE_CONFIDENCE_FLOOR + (1 - IMPORTANCE_CONFIDENCE_FLOOR) * e.confidence), 4
                )
        return out

    # ---- API reads ----

    async def list_events(
        self, *, offset: int, limit: int, event_type: EventType | None, primary_only: bool, min_confidence: float
    ) -> tuple[list[tuple[EventClassification, NewsArticle]], int]:
        stmt = (
            select(EventClassification, NewsArticle)
            .join(NewsArticle, NewsArticle.id == EventClassification.article_id)
            .options(joinedload(NewsArticle.source))
            .where(EventClassification.confidence >= min_confidence, NewsArticle.duplicate_of_id.is_(None))
        )
        if event_type:
            stmt = stmt.where(EventClassification.event_type == event_type)
        if primary_only:
            stmt = stmt.where(EventClassification.is_primary.is_(True))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await self.session.execute(stmt.order_by(NewsArticle.published_at.desc(), EventClassification.id.desc()).offset(offset).limit(limit))).all()
        return [(e, a) for e, a in rows], total

    async def event_counts(self) -> dict[EventType, int]:
        stmt = (
            select(EventClassification.event_type, func.count())
            .join(NewsArticle, NewsArticle.id == EventClassification.article_id)
            .where(EventClassification.is_primary.is_(True), NewsArticle.duplicate_of_id.is_(None))
            .group_by(EventClassification.event_type)
        )
        return {t: n for t, n in (await self.session.execute(stmt)).all()}

    async def assessments_for_article(self, article_id: int) -> list[StockImpactAssessment]:
        stmt = (
            select(StockImpactAssessment)
            .where(StockImpactAssessment.article_id == article_id)
            .order_by(StockImpactAssessment.severity_score.desc())
        )
        return list((await self.session.scalars(stmt)).all())

    async def assessments_for_articles(self, article_ids: Sequence[int]) -> dict[int, list[StockImpactAssessment]]:
        out: dict[int, list[StockImpactAssessment]] = {}
        if not article_ids:
            return out
        stmt = (
            select(StockImpactAssessment)
            .where(StockImpactAssessment.article_id.in_(list(article_ids)))
            .order_by(StockImpactAssessment.severity_score.desc())
        )
        for a in (await self.session.scalars(stmt)).all():
            out.setdefault(a.article_id, []).append(a)
        return out

    async def assessments_for_company(
        self, company_id: int, *, since: datetime, offset: int, limit: int
    ) -> tuple[list[tuple[StockImpactAssessment, NewsArticle]], int]:
        stmt = (
            select(StockImpactAssessment, NewsArticle)
            .join(NewsArticle, NewsArticle.id == StockImpactAssessment.article_id)
            .options(joinedload(NewsArticle.source))
            .where(StockImpactAssessment.company_id == company_id, NewsArticle.published_at >= since, NewsArticle.duplicate_of_id.is_(None))
        )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await self.session.execute(stmt.order_by(NewsArticle.published_at.desc(), StockImpactAssessment.severity_score.desc()).offset(offset).limit(limit))).all()
        return [(a, n) for a, n in rows], total

    async def assessments_for_sector(
        self, sector_id: int, *, since: datetime, offset: int, limit: int
    ) -> tuple[list[tuple[StockImpactAssessment, NewsArticle]], int]:
        stmt = (
            select(StockImpactAssessment, NewsArticle)
            .join(NewsArticle, NewsArticle.id == StockImpactAssessment.article_id)
            .options(joinedload(NewsArticle.source))
            .where(StockImpactAssessment.sector_id == sector_id, StockImpactAssessment.company_id.is_(None),
                   NewsArticle.published_at >= since, NewsArticle.duplicate_of_id.is_(None))
        )  # fmt: skip
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await self.session.execute(stmt.order_by(NewsArticle.published_at.desc(), StockImpactAssessment.severity_score.desc()).offset(offset).limit(limit))).all()
        return [(a, n) for a, n in rows], total

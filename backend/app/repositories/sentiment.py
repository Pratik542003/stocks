from collections.abc import Sequence

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.analysis import ModelVersion, SentimentResult
from app.models.news import NewsArticle, NewsSource

TASK = "sentiment"


class SentimentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_model_version(self, name: str, version: str) -> ModelVersion | None:
        stmt = select(ModelVersion).where(ModelVersion.name == name, ModelVersion.version == version)
        return (await self.session.scalars(stmt)).one_or_none()

    async def deactivate_other_versions(self, keep_id: int) -> None:
        await self.session.execute(
            update(ModelVersion)
            .where(ModelVersion.task == TASK, ModelVersion.id != keep_id)
            .values(is_active=False)
        )

    def _pending(self, model_version_id: int):  # type: ignore[no-untyped-def]
        already = select(SentimentResult.article_id).where(
            SentimentResult.model_version_id == model_version_id
        )
        return (
            select(NewsArticle, NewsSource.credibility_score)
            .join(NewsSource, NewsSource.id == NewsArticle.source_id)
            .where(NewsArticle.language == "en", NewsArticle.id.not_in(already))
        )

    async def pending_articles(
        self, model_version_id: int, limit: int
    ) -> list[tuple[NewsArticle, float]]:
        stmt = (
            self._pending(model_version_id)
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
            .limit(limit)
        )
        return [(a, c) for a, c in (await self.session.execute(stmt)).all()]

    async def count_pending(self, model_version_id: int) -> int:
        sub = self._pending(model_version_id).subquery()
        return await self.session.scalar(select(func.count()).select_from(sub)) or 0

    async def duplicate_counts(self, article_ids: Sequence[int]) -> dict[int, int]:
        if not article_ids:
            return {}
        stmt = (
            select(NewsArticle.duplicate_of_id, func.count())
            .where(NewsArticle.duplicate_of_id.in_(list(article_ids)))
            .group_by(NewsArticle.duplicate_of_id)
        )
        return {row[0]: row[1] for row in (await self.session.execute(stmt)).all()}

    async def existing_result_article_ids(
        self, model_version_id: int, article_ids: Sequence[int]
    ) -> set[int]:
        stmt = select(SentimentResult.article_id).where(
            SentimentResult.model_version_id == model_version_id,
            SentimentResult.article_id.in_(list(article_ids)),
        )
        return set((await self.session.scalars(stmt)).all())

    async def results_for_rescore(
        self, limit: int | None
    ) -> list[tuple[SentimentResult, NewsArticle, float]]:
        stmt = (
            select(SentimentResult, NewsArticle, NewsSource.credibility_score)
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .join(NewsArticle, NewsArticle.id == SentimentResult.article_id)
            .join(NewsSource, NewsSource.id == NewsArticle.source_id)
            .where(ModelVersion.is_active.is_(True), ModelVersion.task == TASK)
            .order_by(NewsArticle.published_at.desc())
        )
        if limit:
            stmt = stmt.limit(limit)
        return [(r, a, c) for r, a, c in (await self.session.execute(stmt)).all()]

    async def current_sentiments(
        self, article_ids: Sequence[int]
    ) -> dict[int, tuple[SentimentResult, ModelVersion]]:
        """Sentiment from the active model version, keyed by article id."""
        if not article_ids:
            return {}
        stmt = (
            select(SentimentResult, ModelVersion)
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(
                SentimentResult.article_id.in_(list(article_ids)),
                ModelVersion.is_active.is_(True),
                ModelVersion.task == TASK,
            )
        )
        return {r.article_id: (r, mv) for r, mv in (await self.session.execute(stmt)).all()}

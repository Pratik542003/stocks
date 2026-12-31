import logging
import time
from dataclasses import dataclass, field

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.timeutils import utc_now
from app.models.analysis import ModelVersion, SentimentResult
from app.models.news import NewsArticle
from app.repositories.entities import EntityRepository
from app.repositories.impact import ImpactRepository
from app.repositories.model_versions import activate_model_version
from app.repositories.sentiment import SentimentRepository
from app.services.sentiment.engine import SentimentEngine
from app.services.sentiment.scoring import ScoreConfig, ScoreInputs, compute_score
from app.services.sentiment.text import prepare_text

logger = logging.getLogger(__name__)

CHUNK_SIZE = 64


@dataclass
class AnalysisStats:
    analyzed: int = 0
    remaining: int = 0  # articles still without a result for the active model
    model_name: str = ""
    model_version: str = ""
    duration_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


class SentimentService:
    """Runs the classifier over stored articles and persists results and scores."""

    def __init__(self, settings: Settings, engine: SentimentEngine, config: ScoreConfig) -> None:
        self.settings = settings
        self.engine = engine
        self.config = config

    async def ensure_model_version(self, session: AsyncSession) -> ModelVersion:
        """Register the running model and make it the single active sentiment version."""
        desc = await self.engine.describe()
        return await activate_model_version(
            session,
            name=desc.name,
            version=desc.version,
            task=desc.task,
            artifact_uri=desc.artifact_uri,
            description=desc.description,
            metrics=desc.metrics,
        )

    async def analyze_pending(
        self, session: AsyncSession, *, limit: int | None = None
    ) -> AnalysisStats:
        """Classify the newest English articles that have no result yet for the active model."""
        started = time.perf_counter()
        limit = limit or self.settings.sentiment_run_limit
        mv = await self.ensure_model_version(session)
        repo = SentimentRepository(session)
        stats = AnalysisStats(model_name=mv.name, model_version=mv.version)

        rows = await repo.pending_articles(mv.id, limit)
        for start in range(0, len(rows), CHUNK_SIZE):
            chunk = rows[start : start + CHUNK_SIZE]
            stats.analyzed += await self._analyze_chunk(session, repo, mv, chunk)

        stats.remaining = await repo.count_pending(mv.id)
        stats.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.info("sentiment run finished", extra={**stats.__dict__, "errors": len(stats.errors)})
        return stats

    async def _analyze_chunk(
        self,
        session: AsyncSession,
        repo: SentimentRepository,
        mv: ModelVersion,
        chunk: list[tuple[NewsArticle, float]],
    ) -> int:
        predictions = await self.engine.predict(
            [prepare_text(a.title, a.summary, self.settings.sentiment_summary_chars) for a, _ in chunk]
        )
        dup_counts = await repo.duplicate_counts([a.id for a, _ in chunk])
        relevance = await EntityRepository(session).universe_relevance([a.id for a, _ in chunk])
        importance = await ImpactRepository(session).event_importance([a.id for a, _ in chunk])
        now = utc_now()
        results: list[SentimentResult] = []
        for (article, credibility), pred in zip(chunk, predictions, strict=True):
            score = compute_score(
                ScoreInputs(
                    prob_positive=pred.prob_positive,
                    prob_negative=pred.prob_negative,
                    model_confidence=pred.confidence,
                    source_credibility=credibility,
                    published_at=article.published_at,
                    now=now,
                    is_duplicate=article.duplicate_of_id is not None,
                    duplicate_count=dup_counts.get(article.id, 0),
                    company_relevance=relevance.get(article.id),
                    event_importance=importance.get(article.id),
                ),
                self.config,
            )
            results.append(
                SentimentResult(
                    article_id=article.id,
                    model_version_id=mv.id,
                    label=pred.label,
                    confidence=pred.confidence,
                    prob_positive=pred.prob_positive,
                    prob_negative=pred.prob_negative,
                    prob_neutral=pred.prob_neutral,
                    explanation=pred.explanation,
                    sentiment_score=score.sentiment_score,
                    impact_score=score.impact_score,
                    confidence_score=score.confidence_score,
                    score_breakdown=score.breakdown,
                )
            )
        for attempt in range(2):
            try:
                async with session.begin_nested():
                    session.add_all(results)
                    await session.flush()
                return len(results)
            except IntegrityError:
                if attempt == 1:
                    raise
                # Another worker analysed some of these concurrently; keep only the rest.
                taken = await repo.existing_result_article_ids(mv.id, [r.article_id for r in results])
                results = [r for r in results if r.article_id not in taken]
        return 0

    async def rescore(self, session: AsyncSession, *, limit: int | None = None) -> int:
        """Recompute scores from stored probabilities (no model needed).

        Recency decays with time, so stored scores age; run this before relying on
        impact_score for ranking. Model output (label, probabilities) is never changed.
        """
        repo = SentimentRepository(session)
        rows = await repo.results_for_rescore(limit)
        dup_counts = await repo.duplicate_counts([a.id for _, a, _ in rows])
        relevance = await EntityRepository(session).universe_relevance([a.id for _, a, _ in rows])
        importance = await ImpactRepository(session).event_importance([a.id for _, a, _ in rows])
        now = utc_now()
        for result, article, credibility in rows:
            score = compute_score(
                ScoreInputs(
                    prob_positive=result.prob_positive,
                    prob_negative=result.prob_negative,
                    model_confidence=result.confidence,
                    source_credibility=credibility,
                    published_at=article.published_at,
                    now=now,
                    is_duplicate=article.duplicate_of_id is not None,
                    duplicate_count=dup_counts.get(article.id, 0),
                    company_relevance=relevance.get(article.id),
                    event_importance=importance.get(article.id),
                ),
                self.config,
            )
            result.sentiment_score = score.sentiment_score
            result.impact_score = score.impact_score
            result.confidence_score = score.confidence_score
            result.score_breakdown = score.breakdown
        await session.flush()
        return len(rows)

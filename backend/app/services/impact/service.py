import hashlib
import json
import logging
import time
from dataclasses import dataclass, field

from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.timeutils import utc_now
from app.ml.finbert import ModelUnavailable
from app.models.analysis import EventClassification, StockImpactAssessment
from app.models.enums import SentimentLabel
from app.models.news import NewsArticle
from app.repositories.entities import EntityRepository
from app.repositories.impact import ImpactRepository
from app.repositories.model_versions import activate_model_version
from app.services.entity_detection.semantic import Embedder
from app.services.entity_detection.service import EntityService
from app.services.entity_detection.types import DetectionResult
from app.services.impact.classifier import EventClassifier, EventConfig, EventDoc, EventFinding
from app.services.impact.engine import (
    CompanyRef,
    ImpactAnalysis,
    ImpactConfig,
    ImpactEngine,
    ImpactInput,
    UniverseMember,
)
from app.services.impact.rules import rules_fingerprint
from app.services.sentiment.engine import SentimentEngine, SentimentUnavailable

logger = logging.getLogger(__name__)

CHUNK_SIZE = 64


class ImpactUnavailable(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(503, "impact_unavailable", message)


@dataclass
class EventStats:
    analyzed: int = 0
    remaining: int = 0
    with_event: int = 0
    classifier_version: str = ""
    duration_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


@dataclass
class ImpactStats:
    analyzed: int = 0
    remaining: int = 0
    assessments: int = 0
    engine_version: str = ""
    duration_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


class EventService:
    """Classifies events (rules plus optional embeddings) and stores them with their variant."""

    def __init__(self, settings: Settings, embedder: Embedder | None, config: EventConfig | None = None) -> None:
        self.settings = settings
        self.embedder = embedder
        self.config = config or EventConfig()
        self._classifier: EventClassifier | None = None

    @property
    def strict(self) -> bool:
        return self.settings.entity_semantic_backend not in ("auto", "none")

    async def classifier(self) -> EventClassifier:
        """The shared classifier. Embedding prototypes load once; if the model is unavailable the
        classifier degrades to rules only (unless a backend was explicitly requested)."""
        if self._classifier is None:
            clf = EventClassifier(self.embedder, self.config)
            try:
                await run_in_threadpool(clf.warm_up)
            except ModelUnavailable as exc:
                if self.strict:
                    raise ImpactUnavailable(str(exc)) from exc
                logger.warning("event embeddings unavailable; using rules only", extra={"error": str(exc)})
                clf = EventClassifier(None, self.config)
            self._classifier = clf
        return self._classifier

    async def classify_text(self, title: str, summary: str | None, source_slug: str | None) -> list[EventFinding]:
        clf = await self.classifier()
        return (await run_in_threadpool(clf.classify_many, [EventDoc(title, summary, source_slug)]))[0]

    async def analyze_pending(self, session: AsyncSession, *, limit: int | None = None) -> EventStats:
        started = time.perf_counter()
        limit = limit or self.settings.impact_run_limit
        clf = await self.classifier()
        mv = await activate_model_version(
            session, name="event-classifier", version=clf.version, task="event",
            description="Rule patterns plus optional embedding prototypes over 21 event types",
            metrics={"embeddings": clf.embedder.name if clf.embedder else None},
        )  # fmt: skip
        repo = ImpactRepository(session)
        stats = EventStats(classifier_version=clf.version)
        rows = await repo.pending_events(mv.id, limit)
        for start in range(0, len(rows), CHUNK_SIZE):
            chunk = rows[start : start + CHUNK_SIZE]
            docs = [EventDoc(a.title, a.summary, slug) for a, slug, _ in chunk]
            results = await run_in_threadpool(clf.classify_many, docs)
            await repo.delete_events([a.id for a, _, _ in chunk])
            now = utc_now()
            for (article, _, _), findings in zip(chunk, results, strict=True):
                for f in findings:
                    session.add(
                        EventClassification(
                            article_id=article.id, event_type=f.event, confidence=f.confidence,
                            method=f.method, is_primary=f.is_primary, matched_keywords=f.matched,
                            variant=f.variant, variant_certain=f.variant_certain, magnitude=f.magnitude,
                            is_hedged=f.hedged, rule_score=f.rule_score, ml_score=f.ml_score,
                            model_version_id=mv.id,
                        )
                    )  # fmt: skip
                article.events_analyzed_at = now
                article.events_model_version_id = mv.id
                stats.with_event += 1 if findings else 0
            await session.flush()
            stats.analyzed += len(chunk)
        stats.remaining = await repo.count_pending_events(mv.id)
        stats.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.info("event run finished", extra={**stats.__dict__, "errors": len(stats.errors)})
        return stats


class ImpactService:
    def __init__(
        self,
        settings: Settings,
        config: ImpactConfig,
        *,
        events: EventService,
        entities: EntityService,
        sentiment: SentimentEngine,
    ) -> None:
        self.settings = settings
        self.config = config
        self.engine = ImpactEngine(config)
        self.events = events
        self.entities = entities
        self.sentiment = sentiment

    @property
    def version(self) -> str:
        cfg = hashlib.sha256(json.dumps(self.config.model_dump(), sort_keys=True).encode()).hexdigest()[:6]
        return f"r1.{rules_fingerprint()}.{cfg}"

    async def _universe(self, session: AsyncSession) -> dict[str, list[UniverseMember]]:
        out: dict[str, list[UniverseMember]] = {}
        for c in await EntityRepository(session).active_companies():
            if c.sector:
                out.setdefault(c.sector.name, []).append(UniverseMember(c.id, c.ticker, c.name))
        return out

    # ---- stored articles ----

    async def analyze_pending(self, session: AsyncSession, *, limit: int | None = None, redo: bool = False) -> ImpactStats:
        """Assess impact for articles missing it under the current engine version.

        With `redo`, the newest `limit` articles are re-assessed even if already done, e.g. after
        sentiment or entity results arrived later than the first assessment."""
        started = time.perf_counter()
        limit = limit or self.settings.impact_run_limit
        mv = await activate_model_version(
            session, name="impact-engine", version=self.version, task="impact",
            description="Event variant x configurable sector/company rules -> estimated direction, severity and horizon",
            metrics={"config": self.config.model_dump()},
        )  # fmt: skip
        repo = ImpactRepository(session)
        universe = await self._universe(session)
        sector_ids = {s.name: s.id for s in await EntityRepository(session).sectors()}
        stats = ImpactStats(engine_version=self.version)
        rows = await (repo.recent_with_events(limit) if redo else repo.pending_impact(mv.id, limit))
        for start in range(0, len(rows), CHUNK_SIZE):
            chunk = rows[start : start + CHUNK_SIZE]
            ids = [a.id for a, _, _ in chunk]
            events = await repo.events_for(ids)
            mentions = await repo.mentions_for(ids)
            tags = await repo.sector_tags_for(ids)
            sentiments = await repo.sentiment_for(ids)
            await repo.delete_impacts(ids)
            now = utc_now()
            for article, slug, credibility in chunk:
                sent = sentiments.get(article.id)
                ctx = ImpactInput(
                    title=article.title, summary=article.summary, source_slug=slug, source_credibility=credibility,
                    events=[self._finding(e) for e in events.get(article.id, [])],
                    companies=[self._company_ref(m) for m in mentions.get(article.id, [])],
                    sector_scores=tags.get(article.id, {}), universe=universe,
                    sentiment_label=sent.label if sent else None,
                    sentiment_score=sent.sentiment_score if sent else None,
                )  # fmt: skip
                analysis = self.engine.assess(ctx)
                for a in analysis.assessments:
                    session.add(self._row(article, a, sector_ids, mv.id))
                stats.assessments += len(analysis.assessments)
                article.impact_analyzed_at = now
                article.impact_model_version_id = mv.id
            await session.flush()
            stats.analyzed += len(chunk)
        stats.remaining = await repo.count_pending_impact(mv.id)
        stats.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.info("impact run finished", extra={**stats.__dict__, "errors": len(stats.errors)})
        return stats

    @staticmethod
    def _finding(e: EventClassification) -> EventFinding:
        return EventFinding(
            event=e.event_type, confidence=e.confidence, method=e.method, rule_score=e.rule_score or 0.0,
            ml_score=e.ml_score, matched=list(e.matched_keywords or []), variant=e.variant,
            variant_certain=e.variant_certain, magnitude=e.magnitude, hedged=e.is_hedged, is_primary=e.is_primary,
        )  # fmt: skip

    @staticmethod
    def _company_ref(m) -> CompanyRef:  # type: ignore[no-untyped-def]
        return CompanyRef(
            company_id=m.company_id, ticker=m.company.ticker, name=m.company.name,
            sector=m.company.sector.name if m.company.sector else None, relevance=m.relevance_score,
            confidence=m.confidence, matched_text=m.matched_text, match_type=m.match_type.value,
        )  # fmt: skip

    @staticmethod
    def _row(article: NewsArticle, a, sector_ids: dict[str, int], model_version_id: int) -> StockImpactAssessment:  # type: ignore[no-untyped-def]
        return StockImpactAssessment(
            article_id=article.id, company_id=a.company_id, sector_id=sector_ids.get(a.sector) if a.sector else None,
            direction=a.direction, impact_level=a.level, confidence=a.confidence, time_horizon=a.horizon,
            relevance_score=a.relevance, reasoning=a.reasoning, is_estimate=True, event_type=a.event,
            relation=a.relation, severity_score=a.severity, evidence=a.evidence, model_version_id=model_version_id,
        )  # fmt: skip

    # ---- ad-hoc text (no persistence) ----

    async def analyze_text(
        self, session: AsyncSession, title: str, summary: str | None, source_slug: str | None, credibility: float
    ) -> tuple[list[EventFinding], DetectionResult, ImpactAnalysis, tuple[SentimentLabel | None, float | None]]:
        events = await self.events.classify_text(title, summary, source_slug)
        detection, detector = await self.entities.detect_text(session, title, summary)
        tone: tuple[SentimentLabel | None, float | None] = (None, None)
        try:
            pred = (await self.sentiment.predict([f"{title}. {summary}" if summary else title]))[0]
            tone = (pred.label, round(100 * (pred.prob_positive - pred.prob_negative), 1))
        except (SentimentUnavailable, ModelUnavailable):
            pass  # tone is context only; the impact estimate does not require it
        info = detector.index.companies
        ctx = ImpactInput(
            title=title, summary=summary, source_slug=source_slug, source_credibility=credibility, events=events,
            companies=[
                CompanyRef(m.company_id, m.ticker, info[m.company_id].name, info[m.company_id].sector, m.relevance,
                           m.confidence, m.matched_text, m.match_type.value)
                for m in detection.companies
            ],
            sector_scores={s.sector: s.score for s in detection.sectors},
            universe=await self._universe(session), sentiment_label=tone[0], sentiment_score=tone[1],
        )  # fmt: skip
        return events, detection, self.engine.assess(ctx), tone

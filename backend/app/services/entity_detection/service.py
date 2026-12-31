import hashlib
import logging
import time
from dataclasses import dataclass, field

from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.timeutils import utc_now
from app.ml.finbert import ModelUnavailable, ml_packages_installed
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.news import NewsArticle
from app.repositories.entities import EntityRepository
from app.repositories.model_versions import activate_model_version
from app.services.entity_detection.detector import DetectorConfig, EntityDetector
from app.services.entity_detection.matcher import AliasIndex
from app.services.entity_detection.ner import NerBackend, TransformersNer
from app.services.entity_detection.semantic import (
    Embedder,
    SemanticProfiles,
    SentenceTransformerEmbedder,
    sentence_transformers_installed,
)
from app.services.entity_detection.types import CompanyInfo, DetectionResult, Document
from app.services.entity_detection.universe import SECTOR_DESCRIPTIONS, build_universe

logger = logging.getLogger(__name__)

CHUNK_SIZE = 32
TASK = "entity"


class EntityUnavailable(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(503, "entity_detection_unavailable", message)


@dataclass
class EntityStats:
    analyzed: int = 0
    remaining: int = 0
    companies_found: int = 0
    articles_with_companies: int = 0
    detector_version: str = ""
    duration_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


class EntityService:
    """Builds the detector from the database universe and stores per-article detections."""

    def __init__(
        self,
        settings: Settings,
        *,
        ner: NerBackend | None = None,
        embedder: Embedder | None = None,
        use_defaults: bool = True,
    ) -> None:
        self.settings = settings
        if use_defaults:
            ner = ner or self._default_ner()
            embedder = embedder or self._default_embedder()
        self.ner = ner
        self.embedder = embedder
        self._semantic_cache: tuple[str, SemanticProfiles] | None = None

    # ---- optional model selection ----

    def _default_ner(self) -> NerBackend | None:
        choice = self.settings.entity_ner_backend
        if choice == "none" or (choice == "auto" and not ml_packages_installed()):
            return None
        return TransformersNer(self.settings.entity_ner_model)

    def _default_embedder(self) -> Embedder | None:
        choice = self.settings.entity_semantic_backend
        if choice == "none" or (choice == "auto" and not (ml_packages_installed() and sentence_transformers_installed())):
            return None
        return SentenceTransformerEmbedder(self.settings.entity_embedding_model)

    @property
    def strict(self) -> bool:
        s = self.settings
        return s.entity_ner_backend not in ("auto", "none") or s.entity_semantic_backend not in ("auto", "none")

    # ---- detector ----

    async def build_detector(self, session: AsyncSession) -> EntityDetector:
        repo = EntityRepository(session)
        companies = await repo.active_companies()
        sectors = await repo.sectors()
        profiles_by_ticker = {c.ticker: c.profile for c in build_universe()}

        rows = []
        company_profiles: dict[int, str] = {}
        for company in companies:
            profile = profiles_by_ticker.get(company.ticker, company.name)
            info = CompanyInfo(company.id, company.ticker, company.name,
                               company.sector.name if company.sector else None, profile)  # fmt: skip
            rows.append((info, [(a.alias, a.alias_type, a.is_ambiguous) for a in company.aliases]))
            company_profiles[company.id] = profile
        index = AliasIndex.from_rows(rows)

        sector_names = [s.name for s in sectors]
        sector_profiles = {n: SECTOR_DESCRIPTIONS[n] for n in sector_names if n in SECTOR_DESCRIPTIONS}
        semantic = self._semantic(company_profiles, sector_profiles)
        config = DetectorConfig(semantic_company_threshold=self.settings.entity_semantic_threshold)
        detector = EntityDetector(index, sector_names, ner=self.ner, semantic=semantic, config=config)
        try:
            await run_in_threadpool(detector.warm_up, strict=self.strict)
        except ModelUnavailable as exc:
            raise EntityUnavailable(str(exc)) from exc
        return detector

    def _semantic(
        self, company_profiles: dict[int, str], sector_profiles: dict[str, str]
    ) -> SemanticProfiles | None:
        if self.embedder is None:
            return None
        key = hashlib.sha256(repr((sorted(company_profiles.items()), sorted(sector_profiles.items()))).encode()).hexdigest()
        if self._semantic_cache and self._semantic_cache[0] == key:
            return self._semantic_cache[1]
        profiles = SemanticProfiles(self.embedder, company_profiles, sector_profiles)
        self._semantic_cache = (key, profiles)
        return profiles

    async def detect_text(
        self, session: AsyncSession, title: str, summary: str | None
    ) -> tuple[DetectionResult, EntityDetector]:
        detector = await self.build_detector(session)
        try:
            result = (await run_in_threadpool(detector.detect_many, [Document(title, summary)]))[0]
        except ModelUnavailable as exc:
            raise EntityUnavailable(str(exc)) from exc
        return result, detector

    # ---- batch over stored articles ----

    async def analyze_pending(self, session: AsyncSession, *, limit: int | None = None) -> EntityStats:
        started = time.perf_counter()
        limit = limit or self.settings.entity_run_limit
        detector = await self.build_detector(session)
        mv = await activate_model_version(
            session,
            name="entity-detector",
            version=detector.version,
            task=TASK,
            description="Dictionary + context rules + optional NER and semantic similarity over the "
            "NIFTY 50 / NIFTY Bank / SENSEX universe",
            metrics={"ner": detector.ner.name if detector.ner else None,
                     "embeddings": detector.semantic.embedder.name if detector.semantic else None},
        )  # fmt: skip
        repo = EntityRepository(session)
        sector_ids = {s.name: s.id for s in await repo.sectors()}
        stats = EntityStats(detector_version=detector.version)

        articles = await repo.pending_articles(mv.id, limit)
        for start in range(0, len(articles), CHUNK_SIZE):
            chunk = list(articles[start : start + CHUNK_SIZE])
            try:
                results = await run_in_threadpool(
                    detector.detect_many, [Document(a.title, a.summary) for a in chunk]
                )
            except ModelUnavailable as exc:
                raise EntityUnavailable(str(exc)) from exc
            await self._store(session, repo, mv.id, chunk, results, sector_ids)
            stats.analyzed += len(chunk)
            stats.companies_found += sum(len(r.companies) for r in results)
            stats.articles_with_companies += sum(1 for r in results if r.companies)

        stats.remaining = await repo.count_pending(mv.id)
        stats.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        logger.info("entity run finished", extra={**stats.__dict__, "errors": len(stats.errors)})
        return stats

    async def _store(
        self,
        session: AsyncSession,
        repo: EntityRepository,
        model_version_id: int,
        articles: list[NewsArticle],
        results: list[DetectionResult],
        sector_ids: dict[str, int],
    ) -> None:
        await repo.delete_for_articles([a.id for a in articles])
        now = utc_now()
        for article, result in zip(articles, results, strict=True):
            for m in result.companies:
                session.add(
                    ArticleCompanyMention(
                        article_id=article.id, company_id=m.company_id, match_type=m.match_type,
                        matched_text=m.matched_text[:200], confidence=m.confidence,
                        relevance_score=m.relevance, mention_count=m.count, in_title=m.in_title,
                        evidence=m.evidence, model_version_id=model_version_id,
                    )
                )  # fmt: skip
            for tag in result.sectors:
                if tag.sector in sector_ids:
                    session.add(
                        ArticleSectorTag(
                            article_id=article.id, sector_id=sector_ids[tag.sector], score=tag.score,
                            sources=tag.sources, evidence=tag.evidence, model_version_id=model_version_id,
                        )
                    )  # fmt: skip
            article.entities_analyzed_at = now
            article.entities_model_version_id = model_version_id
        await session.flush()

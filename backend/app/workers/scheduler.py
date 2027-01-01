import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.timeutils import IST
from app.database.session import session_scope
from app.repositories.news import NewsRepository
from app.services.entity_detection.service import EntityService
from app.services.impact.service import EventService, ImpactService
from app.services.market_data.service import MarketDataService
from app.services.news.ingestion import IngestionService
from app.services.notifications.service import AlertService
from app.services.sentiment.service import SentimentService

logger = logging.getLogger(__name__)


class NewsScheduler:
    """Runs each active source on its own `fetch_interval_minutes`.

    In-process, so every API worker would run every job. With Redis, a short-lived lock
    ensures only one worker fetches a given source per interval. Without Redis, run a single
    worker (the default `uvicorn` command is single-process). When a sentiment service is
    supplied, new articles are analysed right after each successful fetch.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        service: IngestionService,
        redis: Redis | None,
        sentiment: SentimentService | None = None,
        entities: EntityService | None = None,
        events: EventService | None = None,
        impact: ImpactService | None = None,
        alerts: AlertService | None = None,
        market: MarketDataService | None = None,
        market_cron: tuple[int, int] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.service = service
        self.redis = redis
        self.sentiment = sentiment
        self.entities = entities
        self.events = events
        self.impact = impact
        self.alerts = alerts
        self.market = market
        self.market_cron = market_cron
        self.scheduler = AsyncIOScheduler(timezone="UTC")

    async def start(self) -> None:
        async for session in session_scope(self.session_factory):
            sources = await NewsRepository(session).list_sources(active_only=True)
        for source in sources:
            if self.service.factory.build(source) is None:
                continue
            self.scheduler.add_job(
                self._run,
                IntervalTrigger(minutes=max(source.fetch_interval_minutes, 1), jitter=30),
                args=[source.slug, max(source.fetch_interval_minutes, 1) * 60],
                id=f"ingest:{source.slug}",
                max_instances=1,
                coalesce=True,  # collapse missed runs into one
                misfire_grace_time=60,
            )
        if self.market is not None and self.market_cron is not None:
            hour, minute = self.market_cron
            self.scheduler.add_job(
                self._run_market,
                # Market holidays are handled by the refresh itself (nothing new to fetch).
                CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=IST),
                id="market:daily-prices",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=600,
            )
        self.scheduler.start()
        logger.info("news scheduler started", extra={"jobs": len(self.scheduler.get_jobs())})

    async def _run_market(self) -> None:
        if not await self._acquire("market-daily", 3600):
            logger.info("market refresh skipped; another worker holds the lock")
            return
        try:
            async for session in session_scope(self.session_factory):
                await self.market.refresh(session)  # type: ignore[union-attr]
        except Exception:
            logger.exception("scheduled market refresh failed")

    async def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    async def _acquire(self, slug: str, ttl_seconds: int) -> bool:
        if self.redis is None:
            return True
        try:
            return bool(
                await self.redis.set(f"lock:ingest:{slug}", "1", nx=True, ex=max(ttl_seconds - 5, 5))
            )
        except (RedisError, OSError):
            return True  # Redis trouble must not stop ingestion

    async def _run(self, slug: str, interval_seconds: int) -> None:
        if not await self._acquire(slug, interval_seconds):
            logger.info("ingestion skipped; another worker holds the lock", extra={"source": slug})
            return
        try:
            async for session in session_scope(self.session_factory):
                await self.service.ingest_sources(session, [slug])
        except Exception:  # keep the job alive for the next interval
            logger.exception("scheduled ingestion failed", extra={"source": slug})
            return
        # Each stage has its own transaction, so an ML failure never rolls back ingested articles.
        # Order matters: entities and events feed the scores; impact needs entities, events and tone.
        await self._stage("entity detection", self.entities, slug)
        await self._stage("event classification", self.events, slug)
        await self._stage("sentiment analysis", self.sentiment, slug)
        await self._stage("impact assessment", self.impact, slug)
        await self._stage("alert evaluation", self.alerts, slug)

    async def _stage(self, label: str, service, slug: str) -> None:  # type: ignore[no-untyped-def]
        if service is None:
            return
        try:
            async for session in session_scope(self.session_factory):
                await service.analyze_pending(session)
        except Exception:
            logger.exception(f"scheduled {label} failed", extra={"source": slug})

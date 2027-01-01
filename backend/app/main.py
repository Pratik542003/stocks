import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1.router import api_router
from app.api.ws import router as ws_router
from app.core.config import Settings, get_settings
from app.core.constants import API_V1_PREFIX, FINANCIAL_DISCLAIMER
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.rate_limit import InMemoryRateLimiter, RateLimitMiddleware, RedisRateLimiter
from app.core.redis import create_redis
from app.database.session import create_engine, create_session_factory
from app.services.backtesting.service import BacktestService
from app.services.entity_detection.service import EntityService
from app.services.impact.engine import ImpactConfig
from app.services.impact.service import EventService, ImpactService
from app.services.market_data.service import MarketDataService
from app.services.news.cache import MemoryTTLCache, RedisCache
from app.services.news.fetchers.registry import FetcherFactory
from app.services.news.http_client import PoliteHttpClient
from app.services.news.ingestion import IngestionService
from app.services.news.robots import RobotsChecker
from app.services.notifications.channels import EmailChannel, TelegramChannel, WebSocketChannel
from app.services.notifications.hub import MarketHub
from app.services.notifications.service import AlertService
from app.services.sentiment.engine import SentimentEngine
from app.services.sentiment.scoring import ScoreConfig
from app.services.sentiment.service import SentimentService
from app.workers.scheduler import NewsScheduler

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.redis = await create_redis(settings)

        cache = RedisCache(app.state.redis) if app.state.redis else MemoryTTLCache()
        http = PoliteHttpClient(
            user_agent=settings.news_user_agent,
            timeout=settings.http_timeout_seconds,
            max_retries=settings.http_max_retries,
            backoff_seconds=settings.http_backoff_seconds,
            cache=cache,
        )
        robots = RobotsChecker(http) if settings.respect_robots_txt else None
        app.state.news_http = http
        app.state.ingestion_service = IngestionService(
            settings,
            FetcherFactory(
                http=http,
                robots=robots,
                cache_ttl=settings.news_cache_ttl_seconds,
                newsapi_key=settings.newsapi_key,
            ),
        )
        scheduler: NewsScheduler | None = None
        app.state.sentiment_engine = SentimentEngine(settings)
        app.state.sentiment_service = SentimentService(
            settings,
            app.state.sentiment_engine,
            ScoreConfig.from_overrides(settings.score_config),
        )
        app.state.entity_service = EntityService(settings)
        app.state.event_service = EventService(settings, app.state.entity_service.embedder)
        app.state.impact_service = ImpactService(
            settings,
            ImpactConfig.from_overrides(settings.impact_config),
            events=app.state.event_service,
            entities=app.state.entity_service,
            sentiment=app.state.sentiment_engine,
        )
        app.state.market_service = MarketDataService(settings)
        app.state.backtest_service = BacktestService(
            settings, app.state.session_factory, app.state.market_service
        )
        try:
            if await app.state.backtest_service.recover_interrupted():
                logger.warning("marked interrupted backtest runs as failed")
        except Exception as exc:  # schema not migrated yet; the health check will show it
            logger.warning("could not check for interrupted backtests (%s)", type(exc).__name__)
        app.state.hub = MarketHub(settings.ws_max_connections, app.state.redis)
        await app.state.hub.start()
        notify_http = httpx.AsyncClient(timeout=settings.notification_timeout_seconds)
        app.state.alert_service = AlertService(
            settings,
            app.state.hub,
            {
                "telegram": TelegramChannel(
                    settings.telegram_bot_token, client=notify_http, timeout=settings.notification_timeout_seconds
                ),
                "email": EmailChannel(settings),
                "websocket": WebSocketChannel(app.state.hub),
            },
        )
        if settings.scheduler_enabled:
            scheduler = NewsScheduler(
                app.state.session_factory,
                app.state.ingestion_service,
                app.state.redis,
                sentiment=app.state.sentiment_service if settings.sentiment_after_ingest else None,
                entities=app.state.entity_service if settings.entity_after_ingest else None,
                events=app.state.event_service if settings.impact_after_ingest else None,
                impact=app.state.impact_service if settings.impact_after_ingest else None,
                alerts=app.state.alert_service if settings.alert_after_ingest else None,
                market=app.state.market_service if settings.market_after_close_enabled else None,
                market_cron=(settings.market_after_close_hour_ist, settings.market_after_close_minute_ist),
            )
            await scheduler.start()

        if settings.rate_limit_enabled:
            app.state.notification_limiter = (
                RedisRateLimiter(app.state.redis, 5, 60)
                if app.state.redis else InMemoryRateLimiter(5, 60)
            )
            app.state.rate_limiter = (
                RedisRateLimiter(
                    app.state.redis, settings.rate_limit_requests, settings.rate_limit_window_seconds
                )
                if app.state.redis
                else InMemoryRateLimiter(
                    settings.rate_limit_requests, settings.rate_limit_window_seconds
                )
            )
        logger.info("startup complete", extra={"env": settings.app_env, "version": __version__})
        try:
            yield
        finally:
            if scheduler:
                await scheduler.shutdown()
            await app.state.backtest_service.shutdown()
            await app.state.hub.stop()
            await notify_http.aclose()
            await http.aclose()
            if app.state.redis:
                await app.state.redis.aclose()
            await engine.dispose()
            logger.info("shutdown complete")

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "News, sentiment and market-impact analysis for Indian equities.\n\n"
            f"**Disclaimer:** {FINANCIAL_DISCLAIMER}\n\n"
            "All timestamps are UTC (ISO-8601, `Z` suffix); display them in IST (Asia/Kolkata)."
        ),
        debug=settings.debug,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.redis = None
    app.state.rate_limiter = None
    app.state.notification_limiter = None

    # Middleware added last is outermost: CORS wraps request-context wraps rate limiting,
    # so even 429 responses carry CORS headers and a request ID.
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-RateLimit-Limit", "X-RateLimit-Remaining", "Retry-After"],
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=API_V1_PREFIX)
    app.include_router(ws_router)
    return app


app = create_app()

"""Fetch news from the command line (also supports historical backfill).

Examples (run from the backend directory):
    python -m scripts.ingest_news                          # all active sources
    python -m scripts.ingest_news --source rbi --source fed
    python -m scripts.ingest_news --source sample          # offline synthetic fixtures
    python -m scripts.ingest_news --source gdelt --since 2026-11-01 --until 2026-11-15
"""

import argparse
import asyncio
import json
from dataclasses import asdict
from datetime import UTC, datetime

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import create_engine, create_session_factory, session_scope
from app.services.news.cache import MemoryTTLCache
from app.services.news.fetchers.registry import FetcherFactory
from app.services.news.http_client import PoliteHttpClient
from app.services.news.ingestion import IngestionService
from app.services.news.robots import RobotsChecker


def _parse_date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)  # bare dates are UTC


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--source", action="append", dest="sources", help="source slug (repeatable)")
    parser.add_argument("--since", type=_parse_date, help="ISO date/time; bare dates are UTC")
    parser.add_argument("--until", type=_parse_date)
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings.log_level, json_logs=False)
    engine = create_engine(settings)
    http = PoliteHttpClient(
        user_agent=settings.news_user_agent,
        timeout=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
        backoff_seconds=settings.http_backoff_seconds,
        cache=MemoryTTLCache(),
    )
    service = IngestionService(
        settings,
        FetcherFactory(
            http=http,
            robots=RobotsChecker(http) if settings.respect_robots_txt else None,
            cache_ttl=settings.news_cache_ttl_seconds,
            newsapi_key=settings.newsapi_key,
        ),
    )
    try:
        async for session in session_scope(create_session_factory(engine)):
            results = await service.ingest_sources(
                session, args.sources, since=args.since, until=args.until
            )
        print(json.dumps([asdict(r) for r in results], indent=2))
    finally:
        await http.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

from collections.abc import AsyncIterator
from datetime import datetime
from email.utils import format_datetime

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app
from app.models import Base
from app.services.news.fetchers.registry import FetcherFactory
from app.services.news.http_client import PoliteHttpClient
from app.services.news.ingestion import IngestionService


def make_settings(**overrides) -> Settings:
    values = dict(
        app_env="test",
        database_url="sqlite+aiosqlite:///:memory:",
        secret_key="test-secret-key-that-is-long-enough-0123456789",
        log_json=False,
        log_level="WARNING",
        redis_url=None,
        scheduler_enabled=False,
        telegram_bot_token=None,
        smtp_host=None,
        smtp_from=None,
        rate_limit_requests=1000,
        sentiment_backend="lexicon",  # tests must never download or load FinBERT
        entity_ner_backend="none",  # ...nor the NER or embedding models
        entity_semantic_backend="none",
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
async def make_client():
    """Factory so individual tests can tweak settings (e.g. a tiny rate limit)."""
    stack: list = []

    async def _make(**overrides) -> AsyncClient:
        app = create_app(make_settings(**overrides))
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        stack.append((ctx, client))
        client.app = app  # type: ignore[attr-defined]
        return client

    yield _make
    for ctx, client in reversed(stack):
        await client.aclose()
        await ctx.__aexit__(None, None, None)


@pytest.fixture
async def client(make_client) -> AsyncIterator[AsyncClient]:
    yield await make_client()


@pytest.fixture
async def session(client):
    async with client.app.state.session_factory() as s:
        yield s


async def no_sleep(_: float) -> None:
    return None


def make_http(handler, **kwargs) -> PoliteHttpClient:
    """HTTP client wired to an in-process handler; never touches the network."""
    kwargs.setdefault("max_retries", 0)
    return PoliteHttpClient(
        user_agent="test-agent",
        transport=httpx.MockTransport(handler),
        sleep=no_sleep,
        **kwargs,
    )


def make_service(settings: Settings, http: PoliteHttpClient, **factory_kwargs) -> IngestionService:
    factory = FetcherFactory(
        http=http,
        robots=factory_kwargs.pop("robots", None),
        cache_ttl=0,
        newsapi_key=factory_kwargs.pop("newsapi_key", None),
    )
    return IngestionService(settings, factory)


def rss_xml(items: list[tuple[str, str, datetime | None]]) -> str:
    """Build an RSS 2.0 document from (title, link, published) tuples."""
    body = ""
    for title, link, published in items:
        date = f"<pubDate>{format_datetime(published)}</pubDate>" if published else ""
        body += f"<item><title><![CDATA[{title}]]></title><link>{link}</link>{date}</item>"
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>{body}</channel></rss>'


@pytest.fixture
async def admin_token(client, session) -> str:
    from app.core.security import hash_password
    from app.models import User

    session.add(
        User(email="admin@example.com", hashed_password=hash_password("admin-password-1"),
             is_superuser=True)
    )  # fmt: skip
    await session.commit()
    r = await client.post(
        "/api/v1/auth/token", data={"username": "admin@example.com", "password": "admin-password-1"}
    )
    return r.json()["access_token"]

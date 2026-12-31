from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.timeutils import to_ist
from app.database.seed import seed_reference_data
from app.models import Company, NewsArticle, NewsSource, Watchlist, WatchlistItem
from app.models.enums import SourceType
from app.services.entity_detection.normalize import normalize_alias


async def test_seed_is_idempotent(session):
    first = await seed_reference_data(session)
    second = await seed_reference_data(session)
    assert first["sectors"] == 19 and first["companies"] == 59
    assert all(v == 0 for v in second.values())
    lt = (await session.scalars(select(Company).where(Company.ticker == "LT"))).one()
    assert lt.sector.name == "Infrastructure"
    assert {a.normalized_alias for a in lt.aliases} >= {"l&t", "lt", "larsen & toubro"}


async def test_datetimes_round_trip_as_utc_and_naive_is_rejected(session):
    source = NewsSource(name="S", slug="s", source_type=SourceType.SAMPLE)
    session.add(source)
    await session.flush()
    source_id = source.id
    ist = timezone(timedelta(hours=5, minutes=30))
    published = datetime(2026, 1, 5, 9, 30, tzinfo=ist)
    article = NewsArticle(
        source_id=source_id, title="t", url="https://x", url_hash="h1", title_hash="t1",
        published_at=published, fetched_at=published,
    )
    session.add(article)
    await session.commit()
    session.expire_all()
    stored = (await session.scalars(select(NewsArticle))).one()
    assert stored.published_at == datetime(2026, 1, 5, 4, 0, tzinfo=UTC)
    assert stored.published_at.tzinfo is not None

    session.add(NewsArticle(
        source_id=source_id, title="t", url="https://y", url_hash="h2", title_hash="t2",
        published_at=datetime(2026, 1, 5), fetched_at=published,
    ))
    with pytest.raises(Exception, match="Naive datetime"):
        await session.flush()
    await session.rollback()


async def test_duplicate_url_hash_rejected(session):
    source = NewsSource(name="S2", slug="s2", source_type=SourceType.RSS)
    session.add(source)
    await session.flush()
    now = datetime.now(UTC)
    for _ in range(2):
        session.add(NewsArticle(source_id=source.id, title="t", url="u", url_hash="same",
                                title_hash="t", published_at=now, fetched_at=now))
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_watchlist_item_requires_exactly_one_target(session):
    from app.models import User

    user = User(email="a@b.co", hashed_password="x")
    session.add(user)
    await session.flush()
    wl = Watchlist(user_id=user.id, name="Core")
    session.add(wl)
    await session.flush()
    session.add(WatchlistItem(watchlist_id=wl.id))  # no target
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


def test_normalize_alias_keeps_ampersand():
    assert normalize_alias("  L&T ") == "l&t"
    assert normalize_alias("HDFC-Bank Ltd.") == "hdfc bank ltd"


def test_to_ist_rejects_naive():
    with pytest.raises(ValueError):
        to_ist(datetime(2026, 1, 1))
    assert to_ist(datetime(2026, 1, 1, tzinfo=UTC)).hour == 5


def test_production_requires_strong_secret():
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(_env_file=None, app_env="production")
    s = Settings(_env_file=None, app_env="production", secret_key="x" * 40, cors_origins="https://a.com, https://b.com")
    assert s.cors_origins == ["https://a.com", "https://b.com"]


def test_database_url_is_normalised_to_async_drivers():
    assert Settings(_env_file=None, database_url="postgresql://u:p@h/db").database_url.startswith("postgresql+asyncpg://")
    assert Settings(_env_file=None, database_url="sqlite:///x").is_sqlite

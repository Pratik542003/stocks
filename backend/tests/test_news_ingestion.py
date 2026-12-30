from datetime import timedelta

import httpx
from sqlalchemy import func, select

from app.core.timeutils import utc_now
from app.database.seed import seed_reference_data
from app.models import NewsArticle
from app.repositories.news import NewsRepository
from tests.conftest import make_http, make_service, make_settings, rss_xml


async def _source(session, slug):
    await seed_reference_data(session)
    await session.flush()
    return (await NewsRepository(session).get_sources_by_slugs([slug]))[0]


def _feed_handler(items):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=rss_xml(items))

    return handler


async def test_ingest_inserts_then_skips_existing_and_records_health(session):
    now = utc_now()
    items = [
        ("RBI announces repo rate reduction of 25 bps", "https://rbi.example/1", now - timedelta(hours=2)),
        ("SEBI tightens margin norms for derivatives", "https://sebi.example/2?utm_source=x", now - timedelta(hours=1)),
    ]
    service = make_service(make_settings(), make_http(_feed_handler(items)))
    source = await _source(session, "rbi")  # two configured feeds -> same items twice, deduped by URL

    first = await service.ingest_source(session, source)
    assert first.status == "success"
    assert first.fetched == 4 and first.inserted == 2 and first.skipped_existing == 2
    assert source.last_status == "success" and source.last_success_at is not None

    second = await service.ingest_source(session, source)
    assert second.inserted == 0 and second.skipped_existing == 4
    await session.commit()
    stored = (await session.scalars(select(NewsArticle))).all()
    assert len(stored) == 2
    assert all(a.published_at.tzinfo is not None and not a.is_sample for a in stored)
    assert stored[0].fetched_at >= stored[0].published_at  # fetch time never replaces publish time


async def test_failed_source_is_recorded_not_raised(session):
    service = make_service(make_settings(), make_http(lambda r: httpx.Response(503)))
    source = await _source(session, "fed")
    stats = await service.ingest_source(session, source)
    assert stats.status == "failed" and stats.errors
    assert source.last_status == "failed" and source.last_error
    assert source.last_success_at is None


async def test_source_without_fetcher_or_key_is_skipped(session):
    service = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    nse = await _source(session, "nse")
    assert (await service.ingest_source(session, nse)).status == "skipped"
    newsapi = await _source(session, "newsapi")
    stats = await service.ingest_source(session, newsapi)
    assert stats.status == "skipped" and "NEWSAPI_KEY" in newsapi.last_error


async def test_invalid_and_future_articles_are_rejected(session):
    now = utc_now()
    items = [
        ("Valid headline about markets today", "https://x.example/ok", now - timedelta(hours=3)),
        ("Future dated headline from the clock skew", "https://x.example/future", now + timedelta(days=2)),
        ("Undated headline must be dropped", "https://x.example/nodate", None),
        ("Bad scheme headline", "ftp://x.example/file", now),
    ]
    service = make_service(make_settings(), make_http(_feed_handler(items)))
    source = await _source(session, "fed")
    stats = await service.ingest_source(session, source)
    assert stats.inserted == 1
    assert stats.skipped_invalid >= 3


async def test_explicit_range_filters_backfill(session):
    now = utc_now()
    items = [
        ("Old story about quarterly results season", "https://x.example/old", now - timedelta(days=10)),
        ("Recent story about interest rate outlook", "https://x.example/new", now - timedelta(days=1)),
    ]
    service = make_service(make_settings(), make_http(_feed_handler(items)))
    source = await _source(session, "fed")
    stats = await service.ingest_source(session, source, since=now - timedelta(days=3))
    assert stats.inserted == 1 and stats.skipped_out_of_range == 1


async def test_duplicates_are_linked_within_and_across_runs(session):
    now = utc_now()
    t = now - timedelta(hours=5)
    run1 = [
        ("RBI announces repo rate reduction of 25 bps", "https://a.example/1", t),
        ("RBI announces repo rate reduction of 25 bps today", "https://b.example/1", t + timedelta(minutes=10)),
        ("Sensex gains 300 points as banks rally strongly", "https://a.example/2", t),
    ]
    run2 = [
        ("RBI Announces Repo Rate Reduction Of 25 bps", "https://c.example/1", t + timedelta(hours=1)),
        ("Sensex gains 500 points as banks rally strongly", "https://c.example/2", t + timedelta(hours=1)),
    ]
    source = await _source(session, "rss-markets")  # media source: fuzzy matching enabled
    s1 = await make_service(make_settings(), make_http(_feed_handler(run1))).ingest_source(session, source)
    assert s1.inserted == 3 and s1.duplicates_linked == 1

    s2 = await make_service(make_settings(), make_http(_feed_handler(run2))).ingest_source(session, source)
    assert s2.inserted == 2 and s2.duplicates_linked == 1  # the 500-point story is distinct

    rows = {a.url: a for a in (await session.scalars(select(NewsArticle))).all()}
    original = rows["https://a.example/1"]
    assert original.duplicate_of_id is None  # earliest report stays canonical
    assert rows["https://b.example/1"].duplicate_of_id == original.id
    assert rows["https://c.example/1"].duplicate_of_id == original.id
    assert rows["https://c.example/2"].duplicate_of_id is None


async def test_regulator_templated_titles_are_not_linked_as_duplicates(session):
    t = utc_now() - timedelta(hours=2)
    base = "Reserve Bank of India ({} Co-operative Banks - Digital Banking Channels Authorisation) Amendment Directions, 2026"
    items = [
        (base.format("Urban"), "https://rbi.example/urban", t),
        (base.format("Rural"), "https://rbi.example/rural", t),
    ]
    source = await _source(session, "rbi")
    stats = await make_service(make_settings(), make_http(_feed_handler(items))).ingest_source(session, source)
    assert stats.inserted == 2 and stats.duplicates_linked == 0


async def test_sample_source_loads_flagged_fixtures_and_is_idempotent(session):
    service = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    source = await _source(session, "sample")
    first = await service.ingest_source(session, source)
    assert first.status == "success" and first.inserted == 14 and first.duplicates_linked == 1
    again = await service.ingest_source(session, source)
    assert again.inserted == 0

    total = await session.scalar(select(func.count(NewsArticle.id)))
    flagged = await session.scalar(
        select(func.count(NewsArticle.id)).where(NewsArticle.is_sample.is_(True))
    )
    assert total == flagged == 14
    titles = (await session.scalars(select(NewsArticle.title))).all()
    assert all(t.startswith("[SAMPLE]") for t in titles)

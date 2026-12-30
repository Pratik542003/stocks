import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.services.news.cache import MemoryTTLCache
from app.services.news.dedup import DuplicateIndex
from app.services.news.fetchers.gdelt import GdeltFetcher
from app.services.news.fetchers.newsapi import NewsApiFetcher
from app.services.news.fetchers.rss import RssFetcher, parse_feed
from app.services.news.http_client import HttpError, PoliteHttpClient
from app.services.news.robots import RobotsChecker
from app.services.news.text import (
    canonicalize_url,
    clean_text,
    parse_published,
    title_hash,
)
from app.services.news.types import SourceUnavailable
from tests.conftest import make_http, rss_xml

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
SINCE = NOW - timedelta(days=1)


# ---------- text utilities ----------


def test_canonicalize_url_removes_tracking_and_normalises():
    a = canonicalize_url("http://www.Example.com/a/b/?utm_source=x&id=2&fbclid=z#frag")
    assert a == "https://example.com/a/b?id=2"
    assert canonicalize_url("https://example.com/a/b?id=2") == a


def test_title_hash_ignores_case_punctuation_and_entities():
    assert title_hash("Sensex &amp; Nifty: UP 1%!") == title_hash("sensex & nifty up 1%")


@pytest.mark.parametrize(
    "raw,tz,expected_utc,precision",
    [
        ("Wed, 30 Dec 2026 16:00:00", "Asia/Kolkata", "2026-12-30T10:30:00+00:00", "datetime"),  # RBI: no tz
        ("30 Dec 2026 20:00:05 +0530", "UTC", "2026-12-30T14:30:05+00:00", "datetime"),  # SEBI
        ("30 Dec, 2026 +0530", "UTC", "2026-12-29T18:30:00+00:00", "date"),  # SEBI date-only
        ("Tue, 29 Dec 2026 19:00:00 GMT", "UTC", "2026-12-29T19:00:00+00:00", "datetime"),  # Fed
        ("2026-12-30T04:00:00Z", "UTC", "2026-12-30T04:00:00+00:00", "datetime"),
    ],
)
def test_parse_published_real_world_formats(raw, tz, expected_utc, precision):
    parsed = parse_published(raw, tz)
    assert parsed is not None
    assert parsed[0].isoformat() == expected_utc
    assert parsed[1] == precision


@pytest.mark.parametrize("raw", [None, "", "yesterday-ish", "99 Foo 2026"])
def test_parse_published_never_invents_a_time(raw):
    assert parse_published(raw) is None


def test_clean_text_strips_html_and_decodes_entities():
    assert clean_text("<p>Rate &amp; <b>policy</b></p><ul><li>one</li></ul>") == "Rate & policy one"
    assert len(clean_text("x" * 50, 10)) == 10


# ---------- feed parsing ----------


def test_parse_feed_rss_skips_items_without_valid_date_or_link():
    xml = rss_xml(
        [
            ("Valid headline here", "https://a.example/1", NOW),
            ("No date headline", "https://a.example/2", None),
        ]
    )
    out = parse_feed(xml, default_tz="UTC", publisher="Pub", max_items=50)
    assert [a.title for a in out.articles] == ["Valid headline here"]
    assert out.skipped_invalid == 1
    assert out.articles[0].publisher == "Pub"


def test_parse_feed_atom():
    xml = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom headline</title>'
        '<link rel="alternate" href="https://a.example/atom"/>'
        "<updated>2026-12-30T04:00:00Z</updated><summary>&lt;p&gt;Hi&lt;/p&gt;</summary></entry></feed>"
    )
    out = parse_feed(xml, default_tz="UTC", publisher=None, max_items=10)
    assert out.articles[0].url == "https://a.example/atom"
    assert out.articles[0].summary == "Hi"


def test_parse_feed_rejects_entity_expansion_attack():
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        "<rss><channel><item><title>&b;</title></channel></rss>"
    )
    out = parse_feed(bomb, default_tz="UTC", publisher=None, max_items=10)
    assert out.articles == [] and out.errors


def test_parse_feed_invalid_xml_is_reported_not_raised():
    out = parse_feed("<rss><oops>", default_tz="UTC", publisher=None, max_items=10)
    assert out.errors


# ---------- HTTP client ----------


async def test_client_retries_then_succeeds_and_honours_retry_after():
    calls, sleeps = [], []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        if len(calls) == 2:
            return httpx.Response(503)
        return httpx.Response(200, text="ok")

    async def record_sleep(s):
        sleeps.append(s)

    client = PoliteHttpClient(
        user_agent="t", max_retries=3, backoff_seconds=1.0,
        transport=httpx.MockTransport(handler), sleep=record_sleep,
    )  # fmt: skip
    assert await client.get_text("https://x.example/feed", min_interval=0) == "ok"
    assert len(calls) == 3
    assert 7.0 in sleeps  # Retry-After respected


async def test_client_does_not_retry_forbidden():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403)

    client = make_http(handler, max_retries=3)
    with pytest.raises(HttpError) as exc:
        await client.get_text("https://x.example/feed")
    assert exc.value.status == 403 and len(calls) == 1


async def test_client_gives_up_after_max_retries():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500)

    client = make_http(handler, max_retries=2)
    with pytest.raises(HttpError):
        await client.get_text("https://x.example/feed", min_interval=0)
    assert len(calls) == 3


async def test_client_caches_successful_responses():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, text="body")

    client = make_http(handler, cache=MemoryTTLCache())
    for _ in range(3):
        await client.get_text("https://x.example/feed", cache_ttl=60)
    assert len(calls) == 1


async def test_client_throttles_per_host():
    sleeps, now = [], [100.0]

    async def record_sleep(s):
        sleeps.append(s)
        now[0] += s

    client = PoliteHttpClient(
        user_agent="t", transport=httpx.MockTransport(lambda r: httpx.Response(200, text="x")),
        sleep=record_sleep, clock=lambda: now[0],
    )  # fmt: skip
    await client.get_text("https://a.example/1", min_interval=5)
    await client.get_text("https://a.example/2", min_interval=5)
    await client.get_text("https://b.example/1", min_interval=5)  # different host: no wait
    assert sleeps == [5.0]


# ---------- robots.txt ----------


async def test_robots_disallow_blocks_feed_but_missing_robots_allows():
    def handler(request):
        if request.url.host == "blocked.example":
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nDisallow: /feed")
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=rss_xml([("A long enough headline", "https://o.example/1", NOW)]))

    http = make_http(handler)
    robots = RobotsChecker(http)
    assert not await robots.allowed("https://blocked.example/feed")
    assert await robots.allowed("https://open.example/feed")

    config = {"feeds": [{"label": "Blocked", "url": "https://blocked.example/feed"}]}
    out = await RssFetcher(config, http, cache_ttl=0, robots=robots).fetch(since=SINCE, until=None)
    assert out.articles == [] and "robots.txt" in out.errors[0]


async def test_robots_unreachable_is_treated_as_disallowed():
    http = make_http(lambda r: httpx.Response(500))
    assert not await RobotsChecker(http).allowed("https://down.example/feed")


# ---------- fetchers ----------


async def test_rss_fetcher_isolates_failing_feed():
    def handler(request):
        if "bad" in request.url.host:
            return httpx.Response(503)
        return httpx.Response(200, text=rss_xml([("Good feed headline today", "https://g.example/1", NOW)]))

    config = {"feeds": [{"label": "Bad", "url": "https://bad.example/f"},
                        {"label": "Good", "url": "https://good.example/f"}]}  # fmt: skip
    out = await RssFetcher(config, make_http(handler), cache_ttl=0, robots=None).fetch(
        since=SINCE, until=None
    )
    assert len(out.articles) == 1
    assert len(out.errors) == 1 and out.errors[0].startswith("Bad")


async def test_gdelt_parses_articles_and_flags_seendate_basis():
    payload = {"articles": [
        {"url": "https://n.example/a", "title": "RBI keeps rates unchanged", "seendate": "20261230T043000Z",
         "domain": "n.example", "language": "English", "sourcecountry": "India"},
        {"url": "https://n.example/b", "title": "", "seendate": "20261230T043000Z"},
    ]}  # fmt: skip
    seen = {}

    def handler(request):
        seen.update(dict(request.url.params))
        return httpx.Response(200, text=json.dumps(payload))

    fetcher = GdeltFetcher({"queries": ["RBI"]}, make_http(handler), cache_ttl=0)
    out = await fetcher.fetch(since=SINCE, until=NOW)
    assert len(out.articles) == 1 and out.skipped_invalid == 1
    art = out.articles[0]
    assert art.published_at == datetime(2026, 12, 30, 4, 30, tzinfo=UTC)
    assert art.metadata["published_at_basis"] == "gdelt_seendate"
    assert art.language == "en"
    assert seen["startdatetime"] == "20261229120000" and seen["enddatetime"] == "20261230120000"


async def test_gdelt_non_json_and_empty_bodies():
    http = make_http(lambda r: httpx.Response(200, text="Query too short"))
    out = await GdeltFetcher({"queries": ["x"]}, http, cache_ttl=0).fetch(since=SINCE, until=None)
    assert out.errors
    http = make_http(lambda r: httpx.Response(200, text=""))
    out = await GdeltFetcher({"queries": ["x"]}, http, cache_ttl=0).fetch(since=SINCE, until=None)
    assert not out.errors and not out.articles


async def test_newsapi_requires_key_and_parses_results():
    config = {"query": "RBI"}
    with pytest.raises(SourceUnavailable):
        await NewsApiFetcher(config, make_http(lambda r: httpx.Response(200)), api_key=None,
                             cache_ttl=0).fetch(since=SINCE, until=None)  # fmt: skip

    headers = {}

    def handler(request):
        headers.update(request.headers)
        return httpx.Response(200, json={"status": "ok", "articles": [
            {"title": "Nifty ends higher", "url": "https://n.example/1", "publishedAt": "2026-12-30T05:00:00Z",
             "description": "<b>Up</b>", "source": {"name": "Wire"}},
            {"title": "[Removed]", "url": "https://removed.com", "publishedAt": "2026-12-30T05:00:00Z"},
        ]})  # fmt: skip

    out = await NewsApiFetcher(config, make_http(handler), api_key="k", cache_ttl=0).fetch(
        since=SINCE, until=None
    )
    assert headers["x-api-key"] == "k"
    assert [a.title for a in out.articles] == ["Nifty ends higher"]
    assert out.articles[0].summary == "Up" and out.articles[0].publisher == "Wire"
    assert out.skipped_invalid == 1


# ---------- duplicate detection ----------

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _index() -> DuplicateIndex:
    return DuplicateIndex(0.8, timedelta(hours=72))


def test_dedup_exact_normalised_title_is_linked():
    idx = _index()
    idx.add(1, "RBI announces repo rate reduction of 25 bps", title_hash("RBI announces repo rate reduction of 25 bps"), T0)
    title = "RBI Announces Repo Rate Reduction of 25 bps!"
    assert idx.find(title, title_hash(title), T0 + timedelta(minutes=5)) == 1


def test_dedup_near_duplicate_is_linked():
    idx = _index()
    idx.add(1, "RBI announces repo rate reduction of 25 bps", "h1", T0)
    title = "RBI announces repo rate reduction of 25 bps today"
    assert idx.find(title, title_hash(title), T0) == 1


def test_dedup_different_numbers_are_not_duplicates():
    idx = _index()
    idx.add(1, "Sensex gains 300 points as banks rally strongly", "h1", T0)
    title = "Sensex gains 500 points as banks rally strongly"
    assert idx.find(title, title_hash(title), T0) is None


def test_dedup_outside_window_or_short_titles_not_linked():
    idx = _index()
    idx.add(1, "RBI announces repo rate reduction of 25 bps", "h1", T0)
    title = "RBI announces repo rate reduction of 25 bps"
    assert idx.find(title, title_hash(title), T0 + timedelta(days=10)) is None
    idx.add(2, "Sensex opens higher", title_hash("Sensex opens higher"), T0)
    assert idx.find("Sensex opens higher", title_hash("Sensex opens higher"), T0) is None


def test_dedup_unrelated_titles_not_linked():
    idx = _index()
    idx.add(1, "TCS reports quarterly profit above estimates", "h1", T0)
    title = "Brent crude surges on supply disruption fears"
    assert idx.find(title, title_hash(title), T0) is None


def test_dedup_exact_only_mode_keeps_templated_official_titles_apart():
    urban = "Reserve Bank of India (Urban Co-operative Banks - Digital Banking Channels Authorisation) Amendment Directions, 2026"
    rural = urban.replace("Urban", "Rural")
    idx = _index()
    idx.add(1, urban, title_hash(urban), T0)
    assert idx.find(rural, title_hash(rural), T0, fuzzy=True) == 1  # why fuzzy must be off for regulators
    assert idx.find(rural, title_hash(rural), T0, fuzzy=False) is None
    assert idx.find(urban, title_hash(urban), T0, fuzzy=False) == 1

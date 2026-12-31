import httpx
from sqlalchemy import func, select

from app.database.seed import seed_reference_data
from app.models import (
    EventClassification,
    ModelVersion,
    NewsArticle,
    SentimentResult,
    StockImpactAssessment,
)
from app.models.enums import Direction as D
from app.models.enums import EventType as E
from app.repositories.news import NewsRepository
from app.services.impact.engine import ImpactConfig
from app.services.impact.service import ImpactService
from tests.conftest import make_http, make_service, make_settings


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _load_samples(session):
    await seed_reference_data(session)
    ingestion = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    sample = (await NewsRepository(session).get_sources_by_slugs(["sample"]))[0]
    await ingestion.ingest_source(session, sample)
    await session.commit()


async def _pipeline(client, session):
    s = client.app.state
    await _load_samples(session)
    await s.entity_service.analyze_pending(session)
    await s.event_service.analyze_pending(session)
    await s.sentiment_service.analyze_pending(session)
    stats = await s.impact_service.analyze_pending(session)
    await session.commit()
    return stats


async def _by_url(session):
    return {a.url: a for a in (await session.scalars(select(NewsArticle))).all()}


# ---------- pipeline ----------


async def test_pipeline_stores_events_and_estimates_for_the_samples(client, session):
    stats = await _pipeline(client, session)
    assert stats.analyzed == 14 and stats.remaining == 0 and stats.assessments > 30

    articles = await _by_url(session)
    events = {
        url: [(e.event_type, e.variant) for e in (await session.scalars(select(EventClassification).where(EventClassification.article_id == a.id))).all()]
        for url, a in articles.items()
    }
    assert (E.RBI_MONETARY_POLICY, "easing") in events["https://sample.invalid/news/rbi-repo-cut"]
    assert (E.CRUDE_OIL, "rising") in events["https://sample.invalid/news/crude-surge"]
    assert events["https://sample.invalid/news/lt-governor"] == []
    assert all(a.events_model_version_id and a.impact_model_version_id for a in articles.values())  # marked even if empty

    async def rows(url):
        stmt = select(StockImpactAssessment).where(StockImpactAssessment.article_id == articles[url].id)
        return (await session.scalars(stmt)).all()

    rbi = await rows("https://sample.invalid/news/rbi-repo-cut")
    by_sector = {r.sector.name: r for r in rbi if r.company_id is None}
    assert by_sector["Real Estate"].direction == D.BULLISH and by_sector["Banking"].direction == D.MIXED
    assert all(r.is_estimate and r.event_type == E.RBI_MONETARY_POLICY and r.severity_score and r.evidence for r in rbi)
    hdfc = next(r for r in rbi if r.company and r.company.ticker == "HDFCBANK")
    assert hdfc.direction == D.MIXED and hdfc.relation == "sector" and hdfc.sector_id == by_sector["Banking"].sector_id

    crude = {r.company.ticker: r.direction for r in await rows("https://sample.invalid/news/crude-surge") if r.company}
    assert crude["INDIGO"] == D.BEARISH and crude["ONGC"] == D.BULLISH

    tcs = [r for r in await rows("https://sample.invalid/news/tcs-results") if r.company]
    assert [(r.company.ticker, r.direction, r.relation) for r in tcs] == [("TCS", D.BULLISH, "direct")]
    assert await rows("https://sample.invalid/news/lt-governor") == []


async def test_impact_is_refreshed_when_events_are_reclassified_later(client, session):
    import numpy as np

    class Zeros:  # a different embedder name changes the classifier version, so events are re-run
        name = "other/emb"

        def encode(self, texts):
            from app.services.impact.events import EVENT_ORDER

            return np.zeros((len(texts), len(EVENT_ORDER)), dtype=np.float32)

    await _pipeline(client, session)
    s = client.app.state
    assert (await s.impact_service.analyze_pending(session)).analyzed == 0
    from app.services.impact.service import EventService

    reclassified = await EventService(make_settings(), Zeros()).analyze_pending(session)
    assert reclassified.analyzed == 14
    refreshed = await s.impact_service.analyze_pending(session)
    assert refreshed.analyzed == 14  # estimates built from the older events are stale


async def test_redo_reassesses_recent_articles_without_duplicating_rows(client, session):
    await _pipeline(client, session)
    s = client.app.state
    before = await session.scalar(select(func.count(StockImpactAssessment.id)))
    assert (await s.impact_service.analyze_pending(session)).analyzed == 0  # nothing pending
    stats = await s.impact_service.analyze_pending(session, redo=True)
    assert stats.analyzed == 14 and await session.scalar(select(func.count(StockImpactAssessment.id))) == before
    assert (await s.impact_service.analyze_pending(session, limit=3, redo=True)).analyzed == 3


async def test_reruns_are_idempotent_and_a_new_engine_version_replaces_estimates(client, session):
    await _pipeline(client, session)
    s = client.app.state
    count = await session.scalar(select(func.count(StockImpactAssessment.id)))
    assert (await s.event_service.analyze_pending(session)).analyzed == 0
    assert (await s.impact_service.analyze_pending(session)).analyzed == 0

    stricter = ImpactService(make_settings(), ImpactConfig(very_high=0.95, high=0.9, moderate=0.5, low=0.4),
                             events=s.event_service, entities=s.entity_service, sentiment=s.sentiment_engine)  # fmt: skip
    stats = await stricter.analyze_pending(session)
    assert stats.analyzed == 14 and stats.engine_version != s.impact_service.version
    assert await session.scalar(select(func.count(StockImpactAssessment.id))) < count  # replaced, not appended
    active = (await session.scalars(select(ModelVersion).where(ModelVersion.task == "impact", ModelVersion.is_active.is_(True)))).all()
    assert [v.version for v in active] == [stats.engine_version]
    assert {v.task for v in (await session.scalars(select(ModelVersion))).all()} >= {"sentiment", "event", "entity", "impact"}


async def test_event_importance_becomes_a_real_scoring_factor(client, session):
    await _pipeline(client, session)
    factors = {
        a.url: r.score_breakdown["impact"]["factors"]["event_importance"]
        for r, a in (await session.execute(select(SentimentResult, NewsArticle).join(NewsArticle))).all()
    }
    rbi = factors["https://sample.invalid/news/rbi-repo-cut"]
    assert rbi["available"] and rbi["value"] > 0.7  # high-importance event
    assert factors["https://sample.invalid/news/ipo-opens"]["value"] < rbi["value"]
    assert factors["https://sample.invalid/news/lt-governor"]["available"] is False  # nothing recognised: unknown


async def test_scheduler_runs_the_whole_pipeline_in_order(client, session):
    from app.workers.scheduler import NewsScheduler

    s = client.app.state
    await seed_reference_data(session)
    await session.commit()
    ingestion = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    job = NewsScheduler(s.session_factory, ingestion, None, sentiment=s.sentiment_service, entities=s.entity_service,
                        events=s.event_service, impact=s.impact_service)  # fmt: skip
    await job._run("sample", 600)
    assert await session.scalar(select(func.count(StockImpactAssessment.id))) > 0
    assert await session.scalar(select(func.count(SentimentResult.id))) == 14


# ---------- API ----------


async def test_events_endpoints(client, session):
    await _pipeline(client, session)
    types = (await client.get("/api/v1/events/types")).json()
    assert len(types) == 21 and {t["event_type"] for t in types} >= {"RBI Monetary Policy", "Crude Oil Prices"}
    rbi = next(t for t in types if t["event_type"] == "RBI Monetary Policy")
    assert rbi["scope"] == "macro" and rbi["variants"] == ["easing", "tightening", "hold"] and rbi["article_count"] == 1
    assert 0 < rbi["importance"] <= 1

    page = (await client.get("/api/v1/events", params={"page_size": 50})).json()
    assert page["total"] >= 10 and all(i["is_primary"] for i in page["items"])
    only = (await client.get("/api/v1/events", params={"event_type": "Crude Oil Prices"})).json()
    assert only["total"] == 1 and only["items"][0]["variant"] == "rising"
    assert only["items"][0]["article"]["title"].startswith("[SAMPLE]") and only["items"][0]["article"]["event_type"] == "Crude Oil Prices"
    assert (await client.get("/api/v1/events", params={"event_type": "Nonsense"})).status_code == 422


async def test_impact_analyze_endpoint_returns_the_briefs_shape(client, session, admin_token):
    await _load_samples(session)
    body = {"title": "Brent crude surges 4% on supply disruption fears", "source": "rss-markets", "source_credibility": 0.7}
    assert (await client.post("/api/v1/impact/analyze", json=body)).status_code == 401
    r = await client.post("/api/v1/impact/analyze", json=body, headers=_auth(admin_token))
    out = r.json()
    assert r.status_code == 200
    assert out["headline"] == body["title"] and out["event_type"] == "Crude Oil Prices" and out["event_variant"] == "rising"
    assert out["impact_level"] in ("Moderate", "High") and out["is_illustrative"] is True and out["is_estimate"] is True
    assert "Aviation" in out["affected_sectors"] and out["time_horizon"] == "1-3 days"
    stocks = {s["ticker"]: s for s in out["affected_stocks"]}
    assert stocks["INDIGO"]["direction"] == "Bearish" and set(stocks["INDIGO"]) >= {"ticker", "direction", "impact", "reason", "confidence"}
    assert out["sentiment"] in ("Positive", "Negative", "Neutral") and out["sentiment_score"] is not None
    assert "not a price forecast" in out["basis"] and "not investment advice" in out["disclaimer"]
    assert all(a["evidence"] and a["is_estimate"] for a in out["assessments"])

    # tone (negative wording) and expected effect (a rate cut helps housing) disagree: the API says so
    clash = (await client.post("/api/v1/impact/analyze", headers=_auth(admin_token), json={
        "title": "RBI announces repo rate reduction amid fraud concerns and weak demand", "source": "rbi", "source_credibility": 0.95,
    })).json()  # fmt: skip
    assert clash["sentiment"] == "Negative" and clash["tone_note"] and "different things" in clash["tone_note"]
    assert next(s for s in clash["assessments"] if s["sector"] == "Real Estate")["direction"] == "Bullish"

    rate = (await client.post("/api/v1/impact/analyze", headers=_auth(admin_token),
                              json={"title": "RBI announces repo rate reduction of 25 bps", "source": "rbi", "source_credibility": 0.95})).json()
    assert rate["impact_level"] in ("High", "Very High") and {"Banking", "Real Estate", "Automobile"} <= set(rate["affected_sectors"])
    assert next(s for s in rate["affected_stocks"] if s["ticker"] == "HDFCBANK")["direction"] == "Mixed"

    nothing = (await client.post("/api/v1/impact/analyze", headers=_auth(admin_token), json={"title": "Cricket team wins series"})).json()
    assert nothing["event_type"] is None and nothing["impact_level"] == "Negligible" and nothing["assessments"] == []
    assert (await client.post("/api/v1/impact/analyze", json={"title": ""}, headers=_auth(admin_token))).status_code == 422
    assert (await client.post("/api/v1/impact/analyze", headers=_auth(admin_token),
                              json={"title": "x y", "source_credibility": 2})).status_code == 422


async def test_impact_run_and_rules_endpoints(client, session, admin_token):
    await _load_samples(session)
    assert (await client.post("/api/v1/impact/run", json={})).status_code == 401
    run = await client.post("/api/v1/impact/run", json={}, headers=_auth(admin_token))
    body = run.json()
    assert run.status_code == 200 and body["events_analyzed"] == 14 and body["impact_analyzed"] == 14 and body["assessments"] > 0
    assert body["events_remaining"] == body["impact_remaining"] == 0

    rules = (await client.get("/api/v1/impact/rules")).json()
    crude = next(r for r in rules if r["event_type"] == "Crude Oil Prices" and r["variant"] == "rising")
    assert {e["sector"] for e in crude["sector_effects"]} >= {"Aviation", "Oil and Gas"}
    assert crude["company_overrides"]["ONGC"]["direction"] == "Bullish"
    assert all(e["rationale"] for r in rules for e in r["sector_effects"])


async def test_news_endpoints_show_event_and_impact(client, session, admin_token):
    await _pipeline(client, session)
    listing = (await client.get("/api/v1/news", params={"page_size": 50, "include_duplicates": True})).json()
    by_title = {i["title"]: i for i in listing["items"]}
    crude = by_title["[SAMPLE] Brent crude surges on supply disruption fears"]
    assert crude["event_type"] == "Crude Oil Prices" and crude["event_variant"] == "rising"
    assert crude["impact_level"] in ("Low", "Moderate", "High") and "Aviation" in crude["affected_sectors"]
    assert by_title["[SAMPLE] Lt Governor inaugurates new metro line extension"]["event_type"] is None

    detail = (await client.get(f"/api/v1/news/{crude['id']}")).json()
    impact = detail["impact"]
    assert impact["headline"] == crude["title"] and impact["is_illustrative"] is False
    assert impact["event_type"] == "Crude Oil Prices" and impact["affected_stocks"] and impact["assessments"][0]["evidence"]
    assert "tone_note" in impact and impact["sentiment"] is not None

    plain = (await client.get(f"/api/v1/news/{by_title['[SAMPLE] Lt Governor inaugurates new metro line extension']['id']}")).json()
    assert plain["impact"] is None


async def test_stock_and_sector_impact_endpoints(client, session):
    await _pipeline(client, session)
    indigo = (await client.get("/api/v1/stocks/indigo/impact", params={"days": 365})).json()
    assert indigo["total"] >= 1
    first = indigo["items"][0]
    assert first["ticker"] == "INDIGO" and first["direction"] == "Bearish" and first["is_estimate"] is True
    assert first["headline"].startswith("[SAMPLE]") and first["event_variant"] and first["sentiment"] in ("Positive", "Neutral", "Negative")
    assert first["evidence"] is None  # compact in lists, full in article detail

    tcs = (await client.get("/api/v1/stocks/TCS/impact", params={"days": 365})).json()
    assert tcs["total"] >= 1 and {i["relation"] for i in tcs["items"]} >= {"direct"}
    assert (await client.get("/api/v1/stocks/TCS/impact", params={"days": 1})).json()["total"] == 0  # samples are old
    assert (await client.get("/api/v1/stocks/NOPE/impact")).status_code == 404

    sector = (await client.get("/api/v1/sectors/aviation/impact", params={"days": 365})).json()
    assert sector["total"] >= 1 and all(i["target_type"] == "sector" and i["ticker"] is None for i in sector["items"])
    assert any(i["direction"] == "Bearish" for i in sector["items"])
    assert (await client.get("/api/v1/sectors/nonexistent/impact")).status_code == 404
    assert (await client.get("/api/v1/stocks/TCS/impact", params={"days": 0})).status_code == 422

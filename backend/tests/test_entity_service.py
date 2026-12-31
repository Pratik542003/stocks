import httpx
import pytest
from sqlalchemy import func, select

from app.database.seed import seed_reference_data
from app.models import ArticleCompanyMention, ArticleSectorTag, ModelVersion, NewsArticle
from app.repositories.entities import EntityRepository
from app.repositories.news import NewsRepository
from app.services.entity_detection.service import EntityService
from tests.conftest import make_http, make_service, make_settings


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _load_samples(session):
    await seed_reference_data(session)
    ingestion = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    sample = (await NewsRepository(session).get_sources_by_slugs(["sample"]))[0]
    await ingestion.ingest_source(session, sample)
    await session.commit()


def _entities(client) -> EntityService:
    return client.app.state.entity_service


class _NamedNer:
    def __init__(self, name):
        self.name = name

    def extract(self, texts):
        return [[] for _ in texts]


# ---------- service ----------


async def test_samples_are_labelled_correctly_end_to_end(client, session):
    await _load_samples(session)
    stats = await _entities(client).analyze_pending(session)
    await session.commit()
    assert stats.analyzed == 14 and stats.remaining == 0

    from app.services.news.fetchers.sample import SAMPLE_ARTICLES

    expected = {a["url"]: set(a["labels"]["tickers"]) for a in SAMPLE_ARTICLES}
    rows = (
        await session.execute(
            select(NewsArticle.url, ArticleCompanyMention).join(
                ArticleCompanyMention, ArticleCompanyMention.article_id == NewsArticle.id, isouter=True
            )
        )
    ).all()
    found: dict[str, set[str]] = {url: set() for url in expected}
    for url, mention in rows:
        if mention is not None:
            found[url].add(mention.company.ticker)
    assert found == expected  # includes the 'Lt Governor' trap: no company

    sectors = {
        url: {t.sector.name for t in tags}
        for url, tags in [
            (a.url, (await EntityRepository(session).sector_tags_for_articles([a.id])).get(a.id, []))
            for a in (await session.scalars(select(NewsArticle))).all()
        ]
    }
    assert "Oil and Gas" in sectors["https://sample.invalid/news/crude-surge"]
    assert "IT" in sectors["https://sample.invalid/news/tcs-results"]
    assert {"Infrastructure", "Defence"} <= sectors["https://sample.invalid/news/budget-infra-defence"]
    assert sectors["https://sample.invalid/news/lt-governor"] == set()


async def test_entity_run_is_idempotent_and_replaced_when_the_detector_changes(client, session):
    await _load_samples(session)
    service = _entities(client)
    await service.analyze_pending(session)
    count = await session.scalar(select(func.count(ArticleCompanyMention.id)))
    assert count > 0 and (await service.analyze_pending(session)).analyzed == 0

    upgraded = EntityService(make_settings(), ner=_NamedNer("other/ner-model"), use_defaults=False)
    stats = await upgraded.analyze_pending(session)
    assert stats.analyzed == 14 and "ner-model" in stats.detector_version
    assert await session.scalar(select(func.count(ArticleCompanyMention.id))) == count  # replaced, not doubled
    active = (await session.scalars(select(ModelVersion).where(ModelVersion.task == "entity", ModelVersion.is_active.is_(True)))).all()
    assert len(active) == 1 and active[0].version == stats.detector_version


async def test_relevance_feeds_the_score_and_missing_detection_stays_unknown(client, session):
    await _load_samples(session)
    await _entities(client).analyze_pending(session)
    await client.app.state.sentiment_service.analyze_pending(session)
    await session.commit()

    from app.models import SentimentResult

    rows = {
        a.url: r.score_breakdown["impact"]["factors"]["company_relevance"]
        for r, a in (await session.execute(select(SentimentResult, NewsArticle).join(NewsArticle))).all()
    }
    assert rows["https://sample.invalid/news/tcs-results"]["available"] is True
    assert rows["https://sample.invalid/news/tcs-results"]["value"] > 0.5
    assert rows["https://sample.invalid/news/ipo-opens"]["available"] is False  # nothing found != irrelevant
    assert rows["https://sample.invalid/news/lt-governor"]["available"] is False


async def test_rescore_picks_up_entities_detected_after_sentiment(client, session):
    await _load_samples(session)
    sentiment = client.app.state.sentiment_service
    await sentiment.analyze_pending(session)  # sentiment first: relevance unknown
    before = (await session.execute(select(func.count()).select_from(ArticleCompanyMention))).scalar_one()
    assert before == 0
    await _entities(client).analyze_pending(session)
    await sentiment.rescore(session)
    from app.models import SentimentResult

    breakdowns = [r.score_breakdown for r in (await session.scalars(select(SentimentResult))).all()]
    assert any(b["impact"]["factors"]["company_relevance"]["available"] for b in breakdowns)


async def test_universe_relevance_combines_company_and_sector(client, session):
    await _load_samples(session)
    await _entities(client).analyze_pending(session)
    repo = EntityRepository(session)
    ids = {a.url: a.id for a in (await session.scalars(select(NewsArticle))).all()}
    rel = await repo.universe_relevance(list(ids.values()))
    assert rel[ids["https://sample.invalid/news/tcs-results"]] == pytest.approx(0.85)  # TCS ticker confidence
    assert ids["https://sample.invalid/news/lt-governor"] not in rel
    tags = await session.scalar(select(func.count(ArticleSectorTag.id)))
    assert tags > 0


# ---------- API ----------


async def test_stocks_endpoints(client, session):
    await seed_reference_data(session)
    await session.commit()
    get = client.get

    everything = (await get("/api/v1/stocks", params={"page_size": 100})).json()
    assert everything["total"] == 59 and len({s["ticker"] for s in everything["items"]}) == 59
    assert "TATAMOTORS" not in {s["ticker"] for s in everything["items"]}
    for index, n in (("NIFTY50", 50), ("NIFTYBANK", 14), ("SENSEX", 30)):
        assert (await get("/api/v1/stocks", params={"index": index})).json()["total"] == n
    banks = (await get("/api/v1/stocks", params={"sector": "banking", "page_size": 100})).json()
    assert banks["total"] == 14 and all("NIFTYBANK" in s["indices"] for s in banks["items"])
    assert (await get("/api/v1/stocks", params={"q": "infosys"})).json()["items"][0]["ticker"] == "INFY"
    assert (await get("/api/v1/stocks", params={"index": "NIFTY500"})).status_code == 422

    hdfc = (await get("/api/v1/stocks/hdfcbank")).json()
    assert hdfc["indices"] == ["NIFTY50", "NIFTYBANK", "SENSEX"] and hdfc["sector"]["slug"] == "banking"
    assert {"HDFC Bank", "HDFCBANK"} <= {a["alias"] for a in hdfc["aliases"]} and hdfc["isin"]
    missing = await get("/api/v1/stocks/WIPRO")
    assert missing.status_code == 404 and "tracked universe" in missing.json()["error"]["message"]


async def test_sectors_endpoint(client, session):
    await seed_reference_data(session)
    await session.commit()
    sectors = {s["slug"]: s for s in (await client.get("/api/v1/sectors")).json()}
    assert len(sectors) == 19 and sectors["banking"]["company_count"] == 14
    assert sectors["defence"]["company_count"] == 1  # BEL
    assert sectors["real-estate"]["company_count"] == 0  # tracked sector, no index member
    assert sectors["consumer-durables"]["company_count"] == 2  # Asian Paints, Titan
    assert (await client.get("/api/v1/sectors/nonexistent/sentiment")).status_code == 404


async def test_entity_analysis_endpoints(client, session, admin_token):
    await _load_samples(session)
    body = {"title": "Lt Governor inaugurates new metro line", "summary": None}
    assert (await client.post("/api/v1/entities/analyze", json=body)).status_code == 401
    h = _auth(admin_token)

    trap = (await client.post("/api/v1/entities/analyze", json=body, headers=h)).json()
    assert trap["companies"] == [] and "case mismatch" in trap["rejected"][0]["reason"]

    good = (await client.post("/api/v1/entities/analyze", headers=h,
                              json={"title": "Larsen & Toubro secures new orders in infrastructure segment"})).json()
    company = good["companies"][0]
    assert company["ticker"] == "LT" and company["name"] == "Larsen & Toubro Ltd." and company["sector"] == "Infrastructure"
    assert company["evidence"] and good["sectors"][0]["slug"] == "infrastructure" and "can be wrong" in good["note"]
    assert (await client.post("/api/v1/entities/analyze", json={"title": ""}, headers=h)).status_code == 422

    assert (await client.post("/api/v1/entities/run", json={})).status_code == 401
    run = await client.post("/api/v1/entities/run", json={"limit": 100}, headers=h)
    assert run.status_code == 200 and run.json()["analyzed"] == 14 and run.json()["remaining"] == 0
    assert run.json()["articles_with_companies"] == 4  # TCS, Tata Motors, Infosys, L&T


async def test_news_and_stock_endpoints_expose_detections(client, session, admin_token):
    await _load_samples(session)
    h = _auth(admin_token)
    await client.post("/api/v1/entities/run", json={}, headers=h)
    await client.post("/api/v1/sentiment/run", json={}, headers=h)

    tcs = (await client.get("/api/v1/news", params={"ticker": "tcs"})).json()
    assert tcs["total"] == 1
    item = tcs["items"][0]
    assert item["companies"][0]["ticker"] == "TCS" and item["companies"][0]["evidence"] is None
    assert item["sectors"][0]["name"] == "IT" and item["sentiment"]["label"] == "Positive"
    assert (await client.get("/api/v1/news", params={"ticker": "WIPRO"})).json()["total"] == 0
    assert (await client.get("/api/v1/news", params={"sector": "infrastructure"})).json()["total"] >= 2
    assert (await client.get("/api/v1/news", params={"ticker": "TCS", "min_relevance": 0.99})).json()["total"] == 0

    detail = (await client.get(f"/api/v1/news/{item['id']}")).json()
    assert detail["companies"][0]["evidence"] and detail["sectors"][0]["evidence"]

    stock_news = (await client.get("/api/v1/stocks/TCS/news")).json()
    assert stock_news["total"] == 1 and stock_news["items"][0]["relevance"] > 0.5
    assert stock_news["items"][0]["match_type"] == "ticker"
    assert (await client.get("/api/v1/stocks/NOPE/news")).status_code == 404


async def test_sentiment_timelines_for_stock_and_sector(client, session, admin_token):
    await _load_samples(session)
    h = _auth(admin_token)
    await client.post("/api/v1/entities/run", json={}, headers=h)
    await client.post("/api/v1/sentiment/run", json={}, headers=h)

    stock = (await client.get("/api/v1/stocks/TCS/sentiment", params={"days": 365})).json()
    assert stock["subject"] == "TCS" and stock["article_count"] == 1 and stock["scored_article_count"] == 1
    assert stock["weighted_avg_sentiment_score"] > 0 and stock["label_counts"]["Positive"] == 1
    assert stock["daily"] == [{"date": "2026-12-01", "article_count": 1,
                               "avg_sentiment_score": stock["weighted_avg_sentiment_score"]}]  # fmt: skip
    assert "not a forecast" in stock["note"]

    sector = (await client.get("/api/v1/sectors/infrastructure/sentiment", params={"days": 365})).json()
    assert sector["subject_type"] == "sector" and sector["article_count"] >= 2
    assert sum(sector["label_counts"].values()) == sector["article_count"]

    recent = (await client.get("/api/v1/stocks/TCS/sentiment", params={"days": 1})).json()  # sample is old
    assert recent["article_count"] == 0 and recent["weighted_avg_sentiment_score"] is None and recent["daily"] == []
    assert (await client.get("/api/v1/stocks/TCS/sentiment", params={"days": 0})).status_code == 422

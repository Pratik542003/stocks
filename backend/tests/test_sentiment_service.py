import httpx
import pytest
from sqlalchemy import select

from app.core.timeutils import utc_now
from app.database.seed import seed_reference_data
from app.models import ModelVersion, NewsArticle, SentimentResult
from app.models.enums import SentimentLabel
from app.repositories.news import NewsRepository
from app.services.news.ingestion import IngestionService
from app.services.sentiment.engine import SentimentEngine
from app.services.sentiment.scoring import ScoreConfig
from app.services.sentiment.service import SentimentService
from tests.conftest import make_http, make_service, make_settings


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _load_samples(session):
    await seed_reference_data(session)
    service: IngestionService = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    sample = (await NewsRepository(session).get_sources_by_slugs(["sample"]))[0]
    await service.ingest_source(session, sample)
    await session.commit()


def _service(client) -> SentimentService:
    return client.app.state.sentiment_service


# ---------- service ----------


async def test_analyze_pending_persists_results_and_is_idempotent(client, session):
    await _load_samples(session)
    service = _service(client)

    stats = await service.analyze_pending(session)
    await session.commit()
    assert stats.analyzed == 14 and stats.remaining == 0
    assert stats.model_name == "lexicon-baseline"

    results = (await session.scalars(select(SentimentResult))).all()
    assert len(results) == 14
    for r in results:
        assert r.prob_positive + r.prob_negative + r.prob_neutral == pytest.approx(1.0)
        assert -100 <= r.sentiment_score <= 100 and 0 <= r.impact_score <= 100
        assert 0 <= r.confidence_score <= 1 and r.explanation and r.score_breakdown

    again = await service.analyze_pending(session)
    assert again.analyzed == 0
    assert len((await session.scalars(select(SentimentResult))).all()) == 14

    by_title = {
        a.title: r
        for r, a in (
            await session.execute(select(SentimentResult, NewsArticle).join(NewsArticle))
        ).all()
    }
    tcs = by_title["[SAMPLE] TCS reports quarterly profit above estimates"]
    assert tcs.label == SentimentLabel.POSITIVE and tcs.sentiment_score > 0
    rupee = by_title["[SAMPLE] Rupee slips against dollar as oil prices climb"]
    assert rupee.label == SentimentLabel.NEGATIVE and rupee.sentiment_score < 0


async def test_duplicate_and_coverage_flow_into_scores(client, session):
    await _load_samples(session)
    await _service(client).analyze_pending(session)
    rows = {
        a.url: r
        for r, a in (
            await session.execute(select(SentimentResult, NewsArticle).join(NewsArticle))
        ).all()
    }
    original = rows["https://sample.invalid/news/rbi-repo-cut"].score_breakdown
    repeat = rows["https://sample.invalid/news/rbi-repo-cut-b"].score_breakdown
    assert repeat["reliability"]["factors"]["novelty"]["value"] == 0.3
    assert original["reliability"]["factors"]["novelty"]["value"] == 1.0
    assert original["impact"]["factors"]["coverage"]["value"] > 0  # one later outlet repeated it


async def test_non_english_articles_are_not_sent_to_the_model(client, session):
    await _load_samples(session)
    first = (await session.scalars(select(NewsArticle))).first()
    first.language = "hi"
    await session.commit()
    stats = await _service(client).analyze_pending(session)
    assert stats.analyzed == 13


async def test_new_model_version_becomes_active_and_reanalyses(client, session):
    await _load_samples(session)
    await _service(client).analyze_pending(session, limit=5)
    assert (await _service(client).analyze_pending(session)).analyzed == 9

    class V2:
        name, description, version = "fake-model", "fake", "2"

        def artifact_uri(self):
            return None

        def predict_proba(self, texts):
            return [(0.1, 0.1, 0.8)] * len(texts)

    settings = make_settings()
    service2 = SentimentService(settings, SentimentEngine(settings, V2()), ScoreConfig())
    stats = await service2.analyze_pending(session)
    assert stats.model_name == "fake-model" and stats.analyzed == 14
    versions = {v.name: v.is_active for v in (await session.scalars(select(ModelVersion))).all()}
    assert versions == {"lexicon-baseline": False, "fake-model": True}
    assert len((await session.scalars(select(SentimentResult))).all()) == 28  # history kept


async def test_rescore_recomputes_scores_without_a_model(client, session):
    await _load_samples(session)
    await _service(client).analyze_pending(session)
    result = (await session.scalars(select(SentimentResult))).first()
    result.impact_score = 0.0
    original_label, result_id = result.label, result.id
    await session.commit()

    class Exploding:  # proves rescore never calls the model
        def predict_proba(self, texts):
            raise AssertionError("model must not be used")

    settings = make_settings()
    service = SentimentService(settings, SentimentEngine(settings, Exploding()), ScoreConfig())
    assert await service.rescore(session) == 14
    session.expire_all()
    result = (await session.scalars(select(SentimentResult).where(SentimentResult.id == result_id))).one()
    assert result.impact_score > 0 and result.label == original_label
    assert utc_now() >= result.created_at


async def test_scheduler_job_ingests_then_analyses_and_survives_model_failure(client, session):
    from app.ml.finbert import ModelUnavailable
    from app.workers.scheduler import NewsScheduler

    await seed_reference_data(session)
    await session.commit()
    ingestion = make_service(make_settings(), make_http(lambda r: httpx.Response(500)))
    factory = client.app.state.session_factory
    job = NewsScheduler(factory, ingestion, None, sentiment=_service(client))
    await job._run("sample", 600)
    assert len((await session.scalars(select(NewsArticle))).all()) == 14
    assert len((await session.scalars(select(SentimentResult))).all()) == 14

    class Broken:
        name, description, version = "broken", "x", "1"

        def artifact_uri(self):
            return None

        def predict_proba(self, texts):
            raise ModelUnavailable("weights missing")

    settings = make_settings()
    failing = SentimentService(settings, SentimentEngine(settings, Broken()), ScoreConfig())
    await NewsScheduler(factory, ingestion, None, sentiment=failing)._run("sample", 600)  # must not raise
    assert len((await session.scalars(select(NewsArticle))).all()) == 14  # ingestion unaffected


# ---------- API ----------


async def test_analyze_endpoint_requires_auth_and_validates(client, admin_token):
    assert (await client.post("/api/v1/sentiment/analyze", json={"texts": ["x"]})).status_code == 401
    h = _auth(admin_token)
    ok = await client.post(
        "/api/v1/sentiment/analyze",
        json={"texts": ["TCS reports record profit", "Sensex plunges sharply"]},
        headers=h,
    )
    body = ok.json()
    assert ok.status_code == 200 and body["model"]["backend"] == "lexicon"
    assert [r["label"] for r in body["results"]] == ["Positive", "Negative"]
    probs = body["results"][0]["probabilities"]
    assert sum(probs.values()) == pytest.approx(1.0)
    assert body["results"][0]["top_words"] is None and "not a forecast" in body["note"]

    explained = await client.post(
        "/api/v1/sentiment/analyze",
        json={"texts": ["Company reports strong profit today"], "explain": True},
        headers=h,
    )
    assert {w["word"] for w in explained.json()["results"][0]["top_words"][:2]} == {"strong", "profit"}

    for bad in (
        {"texts": []},
        {"texts": ["x"] * 33},
        {"texts": ["   "]},
        {"texts": ["a"] * 6, "explain": True},
        {"texts": ["a" * 2001]},
    ):
        r = await client.post("/api/v1/sentiment/analyze", json=bad, headers=h)
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


async def test_model_status_endpoint(client):
    body = (await client.get("/api/v1/sentiment/model")).json()
    assert body["active_backend"] == "lexicon" and body["configured_backend"] == "lexicon"
    assert body["model_name"] == "lexicon-baseline" and body["license_note"] is None


async def test_run_endpoint_is_superuser_only_and_news_shows_sentiment(client, session, admin_token):
    await _load_samples(session)
    assert (await client.post("/api/v1/sentiment/run", json={})).status_code == 401
    await client.post("/api/v1/auth/register", json={"email": "u@example.com", "password": "password-123"})
    user = (await client.post("/api/v1/auth/token", data={"username": "u@example.com", "password": "password-123"})).json()
    assert (await client.post("/api/v1/sentiment/run", json={}, headers=_auth(user["access_token"]))).status_code == 403

    before = (await client.get("/api/v1/news", params={"page_size": 1})).json()["items"][0]
    assert before["sentiment"] is None

    run = await client.post("/api/v1/sentiment/run", json={"limit": 100}, headers=_auth(admin_token))
    assert run.status_code == 200 and run.json()["analyzed"] == 14 and run.json()["remaining"] == 0

    listing = (await client.get("/api/v1/news", params={"page_size": 50, "include_duplicates": True})).json()
    assert all(i["sentiment"] is not None for i in listing["items"])
    item = listing["items"][0]["sentiment"]
    assert set(item) >= {"label", "confidence", "probabilities", "sentiment_score", "impact_score",
                         "confidence_score", "explanation", "model_name", "model_version", "analyzed_at"}  # fmt: skip
    assert "score_breakdown" not in item

    positive = (await client.get("/api/v1/news", params={"sentiment": "Positive"})).json()
    assert positive["total"] > 0 and all(i["sentiment"]["label"] == "Positive" for i in positive["items"])
    assert (await client.get("/api/v1/news", params={"sentiment": "Bogus"})).status_code == 422

    by_score = (await client.get("/api/v1/news", params={"sort_by": "sentiment_score", "page_size": 50})).json()
    scores = [i["sentiment"]["sentiment_score"] for i in by_score["items"]]
    assert scores == sorted(scores, reverse=True)
    asc = (await client.get("/api/v1/news", params={"sort_by": "impact_score", "order": "asc", "page_size": 50})).json()
    impacts = [i["sentiment"]["impact_score"] for i in asc["items"]]
    assert impacts == sorted(impacts)

    detail = (await client.get(f"/api/v1/news/{listing['items'][0]['id']}")).json()
    assert detail["sentiment"]["score_breakdown"]["unavailable_factors"]

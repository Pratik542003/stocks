import httpx

from app.database.seed import seed_reference_data
from tests.conftest import make_http, make_service, make_settings


async def _prepare(client, session):
    await seed_reference_data(session)
    await session.commit()
    http = make_http(lambda r: httpx.Response(500))
    client.app.state.ingestion_service = make_service(make_settings(), http)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _load_samples(client, token):
    r = await client.post("/api/v1/news/ingest", json={"sources": ["sample"]}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


async def test_ingest_requires_superuser(client, session):
    await _prepare(client, session)
    assert (await client.post("/api/v1/news/ingest", json={})).status_code == 401
    await client.post("/api/v1/auth/register", json={"email": "u@example.com", "password": "password-123"})
    tok = (await client.post("/api/v1/auth/token", data={"username": "u@example.com", "password": "password-123"})).json()
    r = await client.post("/api/v1/news/ingest", json={}, headers=_auth(tok["access_token"]))
    assert r.status_code == 403


async def test_news_listing_filters_sorting_and_pagination(client, session, admin_token):
    await _prepare(client, session)
    result = (await _load_samples(client, admin_token))[0]
    assert result["status"] == "success" and result["inserted"] == 14

    r = await client.get("/api/v1/news", params={"page_size": 5})
    body = r.json()
    assert body["total"] == 13  # duplicate hidden by default
    assert body["pages"] == 3 and len(body["items"]) == 5
    dates = [i["published_at"] for i in body["items"]]
    assert dates == sorted(dates, reverse=True) and dates[0].endswith("Z")
    first = body["items"][0]
    assert first["is_sample"] is True and first["source"]["slug"] == "sample"
    assert first["publisher"] and first["published_at_precision"] == "datetime"

    assert (await client.get("/api/v1/news", params={"include_duplicates": True})).json()["total"] == 14
    assert (await client.get("/api/v1/news", params={"include_sample": False})).json()["total"] == 0
    asc = (await client.get("/api/v1/news", params={"order": "asc", "page_size": 1})).json()
    assert asc["items"][0]["published_at"] < first["published_at"]

    q = (await client.get("/api/v1/news", params={"q": "crude"})).json()
    assert q["total"] == 1 and "crude" in q["items"][0]["title"].lower()
    assert (await client.get("/api/v1/news", params={"source": "rbi"})).json()["total"] == 0

    window = await client.get(
        "/api/v1/news",
        params={"published_from": "2026-12-02T00:00:00Z", "published_to": "2026-12-02T23:59:59Z"},
    )
    assert window.json()["total"] == 3


async def test_news_detail_sources_and_errors(client, session, admin_token):
    await _prepare(client, session)
    await _load_samples(client, admin_token)
    item = (await client.get("/api/v1/news", params={"page_size": 1})).json()["items"][0]
    detail = await client.get(f"/api/v1/news/{item['id']}")
    assert detail.status_code == 200 and "content" in detail.json()

    missing = await client.get("/api/v1/news/999999")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"

    naive = await client.get("/api/v1/news", params={"published_from": "2026-12-02T00:00:00"})
    assert naive.status_code == 422 and naive.json()["error"]["code"] == "naive_datetime"
    assert (await client.get("/api/v1/news", params={"page_size": 1000})).status_code == 422

    sources = {s["slug"]: s for s in (await client.get("/api/v1/news/sources")).json()}
    assert sources["sample"]["last_status"] == "success"
    assert sources["nse"]["is_active"] is False

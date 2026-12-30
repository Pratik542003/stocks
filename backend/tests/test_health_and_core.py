async def test_health_ok(client):
    r = await client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["components"]["database"]["status"] == "ok"
    assert body["components"]["redis"]["status"] == "disabled"
    assert body["display_timezone"] == "Asia/Kolkata"
    assert body["timestamp_utc"].endswith("Z")
    assert body["timestamp_ist"].endswith("+05:30")
    assert "x-request-id" in r.headers


async def test_health_reports_unhealthy_when_database_down(client):
    await client.app.state.engine.dispose()
    client.app.state.session_factory = _broken_factory()
    r = await client.get("/api/v1/health")
    assert r.status_code == 503
    assert r.json()["status"] == "unhealthy"
    assert r.json()["components"]["database"]["status"] == "down"


def _broken_factory():
    class _Broken:
        async def __aenter__(self):
            raise ConnectionError("db down")

        async def __aexit__(self, *exc):
            return False

    return lambda: _Broken()


async def test_unknown_route_uses_error_envelope(client):
    r = await client.get("/api/v1/nope", headers={"X-Request-ID": "abc123"})
    assert r.status_code == 404
    body = r.json()
    assert body["error"]["code"] == "not_found"
    assert r.headers["x-request-id"] == "abc123"


async def test_cors_allows_configured_origin(client):
    r = await client.options(
        "/api/v1/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


async def test_rate_limit_blocks_after_limit_but_exempts_health(make_client):
    client = await make_client(rate_limit_requests=3)
    for _ in range(3):
        assert (await client.get("/api/v1/auth/me")).status_code == 401
    blocked = await client.get("/api/v1/auth/me")
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["retry-after"]) >= 1
    assert (await client.get("/api/v1/health")).status_code == 200

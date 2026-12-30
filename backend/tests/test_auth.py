import pytest

CREDS = {"email": "Trader@Example.com", "password": "correct-horse-battery"}


async def _register(client):
    return await client.post("/api/v1/auth/register", json=CREDS)


async def _login(client, password=CREDS["password"], email="trader@example.com"):
    return await client.post("/api/v1/auth/token", data={"username": email, "password": password})


async def test_register_login_me_flow(client):
    r = await _register(client)
    assert r.status_code == 201
    user = r.json()
    assert user["email"] == "trader@example.com"  # normalised to lower-case
    assert "password" not in user and "hashed_password" not in user
    assert user["created_at"].endswith("Z")

    token = (await _login(client)).json()
    assert token["token_type"] == "bearer"
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["id"] == user["id"]


async def test_duplicate_registration_conflicts(client):
    await _register(client)
    r = await client.post("/api/v1/auth/register", json={**CREDS, "email": "TRADER@example.com"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "email_already_registered"


@pytest.mark.parametrize("password,email", [("wrong-password-1", "trader@example.com"), ("x" * 12, "nobody@example.com")])
async def test_bad_login_is_401(client, password, email):
    await _register(client)
    r = await _login(client, password=password, email=email)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


async def test_me_requires_valid_token(client):
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    r = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401


async def test_validation_errors_are_structured(client):
    r = await client.post("/api/v1/auth/register", json={"email": "not-an-email", "password": "short"})
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["error"]["details"]}
    assert {"body.email", "body.password"} <= fields


async def test_registration_can_be_disabled(make_client):
    client = await make_client(allow_registration=False)
    r = await _register(client)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "registration_disabled"

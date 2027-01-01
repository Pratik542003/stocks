import asyncio
import json

import pytest
import uvicorn
import websockets
from websockets.exceptions import InvalidStatus

from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import Base
from app.models.enums import AlertTrigger, ImpactLevel
from app.models.user import Alert, AlertEvent, User
from app.services.notifications.channels import Recipient, WebSocketChannel
from app.services.notifications.hub import Connection, MarketHub
from app.services.notifications.types import Notification
from tests.conftest import make_settings


@pytest.fixture
async def live():
    """The real app served by uvicorn on a free port, so genuine WebSocket clients can connect."""
    started = []

    async def start(**overrides):
        app = create_app(make_settings(**overrides))
        config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve())
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        started.append((server, task))
        return (
            app,
            f"ws://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/ws/market-updates",
        )

    yield start
    for server, task in started:
        server.should_exit = True
        await task


async def recv(ws, timeout=3.0):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def make_user(app, email="u@example.com"):
    async with app.state.session_factory() as s:
        user = User(email=email, hashed_password=hash_password("correct-horse-battery"))
        s.add(user)
        await s.commit()
        token, _ = create_access_token(str(user.id), app.state.settings)
        return user, token


class TestWebSocket:
    async def test_hello_ping_and_bad_input(self, live):
        _, url = await live()
        async with websockets.connect(url) as ws:
            hello = await recv(ws)
            assert (
                hello["type"] == "hello"
                and hello["authenticated"] is False
                and "estimates" in hello["note"]
            )
            await ws.send(json.dumps({"action": "ping"}))
            assert (await recv(ws))["type"] == "pong"
            await ws.send("not json")
            assert (await recv(ws)) == {"type": "error", "code": "invalid_json"}
            await ws.send(json.dumps({"action": "dance"}))
            assert (await recv(ws))["code"] == "unknown_action"
            await ws.send(json.dumps({"action": []}))
            assert (await recv(ws))["code"] == "unknown_action"
            await ws.send(b"binary")
            assert (await recv(ws))["code"] == "text_required"
            await ws.send("x" * 5000)
            assert (await recv(ws))["code"] == "message_too_large"
            await ws.send(json.dumps({"action": "ping"}))  # still alive after errors
            assert (await recv(ws))["type"] == "pong"

    async def test_authentication(self, live):
        app, url = await live()
        user, token = await make_user(app)
        async with app.state.session_factory() as s:
            alert = Alert(
                user_id=user.id,
                name="a",
                trigger_type=AlertTrigger.HIGH_IMPACT_NEWS,
                channels=["websocket"],
            )
            s.add(alert)
            await s.flush()
            s.add(AlertEvent(alert_id=alert.id, user_id=user.id, trigger_type=AlertTrigger.HIGH_IMPACT_NEWS,
                             dedupe_key="k", title="Earlier alert", message="m", severity=ImpactLevel.HIGH, payload={}))  # fmt: skip
            await s.commit()
        async with websockets.connect(url) as ws:
            await recv(ws)
            await ws.send(json.dumps({"action": "auth", "token": "garbage"}))
            assert (await recv(ws))["code"] == "unauthorized"
            await ws.send(json.dumps({"action": "auth", "token": token}))
            ok = await recv(ws)
            assert (
                ok["type"] == "authenticated"
                and ok["user_id"] == user.id
                and ok["unread_alerts"] == 1
            )
            assert ok["recent_unread"][0]["title"] == "Earlier alert"

    async def test_repeated_bad_tokens_close_the_connection(self, live):
        _, url = await live()
        async with websockets.connect(url) as ws:
            await recv(ws)
            for _ in range(5):
                await ws.send(json.dumps({"action": "auth", "token": "nope"}))
                await recv(ws)
            with pytest.raises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(ws.recv(), 3)
            assert closed.value.rcvd.code == 1008

    async def test_private_access_ends_on_expiry_or_failed_reauthentication(self, live):
        app, url = await live()
        user, token = await make_user(app)
        hub = app.state.hub
        async with websockets.connect(url) as ws:
            await recv(ws)
            for failure in ("expired", "invalid"):
                await ws.send(json.dumps({"action": "auth", "token": token}))
                assert (await recv(ws))["type"] == "authenticated"
                conn = next(iter(hub.connections))
                if failure == "expired":
                    conn.expires_at = 1
                    assert await hub.send_to_user(user.id, {"type": "alert"}) == (0, False)
                    await ws.send(json.dumps({"action": "ping"}))
                    assert (await recv(ws))["type"] == "pong"
                    assert (await recv(ws))["code"] == "token_expired"
                else:
                    await ws.send(json.dumps({"action": "auth", "token": "bad"}))
                    assert (await recv(ws))["code"] == "unauthorized"
                assert conn.user_id is None
                assert await hub.send_to_user(user.id, {"type": "alert"}) == (0, False)

    async def test_public_news_with_subscription_filters(self, live):
        app, url = await live()
        everything, only_infy, only_banking = [await websockets.connect(url) for _ in range(3)]
        try:
            for ws in (everything, only_infy, only_banking):
                await recv(ws)
            await only_infy.send(json.dumps({"action": "subscribe", "tickers": ["infy"]}))
            assert (await recv(only_infy))["tickers"] == ["INFY"]
            await only_banking.send(json.dumps({"action": "subscribe", "sectors": ["Banking"]}))
            assert (await recv(only_banking))["sectors"] == ["banking"]
            await only_banking.send(json.dumps({"action": "subscribe"}))
            assert (await recv(only_banking))["code"] == "nothing_to_subscribe"

            hub = app.state.hub
            await hub.broadcast(
                {
                    "type": "news",
                    "headline": "TCS wins deal",
                    "tickers": ["TCS"],
                    "sectors": ["IT"],
                    "is_estimate": True,
                }
            )
            await hub.broadcast(
                {
                    "type": "news",
                    "headline": "Infosys guidance",
                    "tickers": ["INFY"],
                    "sectors": ["IT"],
                }
            )
            await hub.broadcast(
                {"type": "news", "headline": "Banks rally", "tickers": [], "sectors": ["Banking"]}
            )
            assert [(await recv(everything))["headline"] for _ in range(3)] == [
                "TCS wins deal",
                "Infosys guidance",
                "Banks rally",
            ]
            assert (await recv(only_infy))["headline"] == "Infosys guidance"
            assert (await recv(only_banking))["headline"] == "Banks rally"
            await only_infy.send(json.dumps({"action": "unsubscribe"}))
            assert (await recv(only_infy))["all"] is True
        finally:
            for ws in (everything, only_infy, only_banking):
                await ws.close()

    async def test_alerts_reach_only_the_authenticated_owner(self, live):
        app, url = await live()
        alice, a_token = await make_user(app, "alice@example.com")
        bob, b_token = await make_user(app, "bob@example.com")
        anon = await websockets.connect(url)
        a_ws, b_ws = await websockets.connect(url), await websockets.connect(url)
        try:
            for ws in (anon, a_ws, b_ws):
                await recv(ws)
            for ws, token in ((a_ws, a_token), (b_ws, b_token)):
                await ws.send(json.dumps({"action": "auth", "token": token}))
                assert (await recv(ws))["type"] == "authenticated"
            channel = WebSocketChannel(app.state.hub)
            result = await channel.send(Recipient(alice.id, alice.email, None),
                                        Notification("High-impact news: RBI", "Event: Interest Rates",
                                                     severity="High", payload={"is_estimate": True}))  # fmt: skip
            assert result.status.value == "sent" and result.detail == "1 connection(s)"
            msg = await recv(a_ws)
            assert (
                msg["type"] == "alert"
                and msg["title"].startswith("High-impact news")
                and msg["is_estimate"] is True
            )
            with pytest.raises(TimeoutError):
                await recv(b_ws, timeout=0.4)  # a different user sees nothing
            with pytest.raises(TimeoutError):
                await recv(anon, timeout=0.4)
            offline = await channel.send(
                Recipient(999, "x@example.com", None), Notification("t", "b")
            )
            assert offline.status.value == "skipped" and "saved" in offline.detail
        finally:
            for ws in (anon, a_ws, b_ws):
                await ws.close()

    async def test_foreign_origins_are_refused_but_allowed_ones_and_non_browsers_connect(
        self, live
    ):
        _, url = await live()
        with pytest.raises(InvalidStatus) as refused:
            async with websockets.connect(url, origin="http://evil.example"):
                pass
        assert refused.value.response.status_code == 403
        async with websockets.connect(
            url, origin="http://localhost:5173"
        ) as ws:  # the default CORS origin
            assert (await recv(ws))["type"] == "hello"

    async def test_connection_limit(self, live):
        _, url = await live(ws_max_connections=1)
        async with websockets.connect(url) as first:
            await recv(first)
            with pytest.raises((InvalidStatus, websockets.ConnectionClosed)):
                async with websockets.connect(url) as second:
                    await asyncio.wait_for(second.recv(), 3)


# --- the Redis relay between workers, with an in-memory stand-in for Redis --------------------


class Bus:
    def __init__(self):
        self.subscribers: list[asyncio.Queue] = []
        self.keys = set()


class FakePubSub:
    def __init__(self, bus):
        self.bus = bus
        self.queue: asyncio.Queue = asyncio.Queue()
        bus.subscribers.append(self.queue)

    async def subscribe(self, _channel):
        return None

    async def get_message(self, timeout):
        try:
            return await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            return None

    async def aclose(self):
        self.bus.subscribers.remove(self.queue)


class FakeRedis:
    def __init__(self, bus):
        self.bus = bus

    async def publish(self, _channel, data):
        for q in self.bus.subscribers:
            q.put_nowait({"type": "message", "data": data})
        return len(self.bus.subscribers)

    def pubsub(self):
        return FakePubSub(self.bus)

    async def set(self, key, value, *, nx, ex):
        assert nx and ex > 0
        if key in self.bus.keys:
            return False
        self.bus.keys.add(key)
        return True


class StubSocket:
    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)

    async def close(self, code=1000):
        return None


class TestRedisRelay:
    async def test_message_published_by_one_worker_reaches_a_client_on_another(self):
        bus = Bus()
        worker_a, worker_b = MarketHub(10, FakeRedis(bus)), MarketHub(10, FakeRedis(bus))
        await worker_a.start()
        await worker_b.start()
        assert await worker_a.claim_news(42, 60)
        assert not await worker_b.claim_news(42, 60)
        await asyncio.sleep(0.05)  # listeners subscribe
        remote, local = StubSocket(), StubSocket()
        worker_b.connections.add(Connection(remote, user_id=7))
        worker_a.connections.add(Connection(local, user_id=7))
        reached, relayed = await worker_a.send_to_user(7, {"type": "alert", "title": "t"})
        await asyncio.sleep(0.1)
        assert (reached, relayed) == (1, True)
        assert len(local.messages) == 1  # delivered once locally, not echoed back by its own relay
        assert remote.messages == [{"type": "alert", "title": "t"}]
        await worker_a.broadcast({"type": "news", "tickers": ["TCS"]})
        await asyncio.sleep(0.1)
        assert len(remote.messages) == 2 and len(local.messages) == 2
        await worker_a.stop()
        await worker_b.stop()
        assert bus.subscribers == []

    async def test_broken_clients_are_dropped(self):
        hub = MarketHub(10)

        class Broken(StubSocket):
            async def send_json(self, message):
                raise RuntimeError("closed")

        good, bad = Connection(StubSocket(), user_id=1), Connection(Broken(), user_id=1)
        hub.connections.update({good, bad})
        reached, relayed = await hub.send_to_user(1, {"type": "alert"})
        assert (reached, relayed) == (1, False) and bad not in hub.connections

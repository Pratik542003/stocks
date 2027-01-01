from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.timeutils import utc_now
from app.database.seed import seed_reference_data
from app.models.analysis import (
    EventClassification,
    ModelVersion,
    SentimentResult,
    StockImpactAssessment,
)
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.enums import (
    ClassificationMethod,
    DeliveryStatus,
    Direction,
    EventType,
    ImpactLevel,
    MentionType,
    SentimentLabel,
    TimeHorizon,
)
from app.models.market import Company, Sector
from app.models.news import NewsArticle, NewsSource
from app.models.user import Alert, AlertDelivery, AlertEvent
from app.repositories.alerts import AlertRepository
from app.services.notifications.types import DeliveryResult
from app.workers.scheduler import NewsScheduler
from tests.conftest import make_http, make_service, make_settings, rss_xml

_counter = iter(range(10_000))


class RecordingChannel:
    def __init__(self, name, status=DeliveryStatus.SENT, detail=None):
        self.name, self.status, self.detail, self.sent = name, status, detail, []

    async def send(self, to, notification):
        self.sent.append((to, notification))
        return DeliveryResult(self.name, self.status, self.detail)


class CrashingChannel:
    name = "email"

    async def send(self, to, notification):
        raise RuntimeError("smtp exploded")


async def setup_world(session):
    await seed_reference_data(session)
    session.add(ModelVersion(name="finbert", version="test", task="sentiment", is_active=True))
    await session.commit()


async def company(session, ticker):
    return (await session.scalars(select(Company).where(Company.ticker == ticker))).one()


async def sector(session, name):
    return (await session.scalars(select(Sector).where(Sector.name == name))).one()


async def make_news(
    session, *, title="Headline", minutes_ago=10, source="rss-markets", tone=SentimentLabel.NEGATIVE, score=-40.0,
    companies=None, sectors=None, assessments=(), event=None, analyzed=True, sample=False, hours_ago=None,
):  # fmt: skip
    """A fully analysed article. `assessments`: (ticker|None, sector_name|None, level, direction, relation)."""
    n = next(_counter)
    src = (await session.scalars(select(NewsSource).where(NewsSource.slug == source))).one()
    published = utc_now() - (
        timedelta(hours=hours_ago) if hours_ago is not None else timedelta(minutes=minutes_ago)
    )
    art = NewsArticle(
        source_id=src.id, title=f"{title} {n}", url=f"https://news.test/{n}", url_hash=f"uh{n}", title_hash=f"th{n}",
        published_at=published, fetched_at=utc_now(), is_sample=sample,
        impact_analyzed_at=utc_now() if analyzed else None,
    )  # fmt: skip
    session.add(art)
    await session.flush()
    for ticker, rel in (companies or {}).items():
        c = await company(session, ticker)
        session.add(ArticleCompanyMention(article_id=art.id, company_id=c.id, match_type=MentionType.NAME,
                                          matched_text=ticker, confidence=0.9, relevance_score=rel, mention_count=1,
                                          in_title=True, evidence=[]))  # fmt: skip
    for name, score_ in (sectors or {}).items():
        s = await sector(session, name)
        session.add(
            ArticleSectorTag(
                article_id=art.id, sector_id=s.id, score=score_, sources=["rule"], evidence=[]
            )
        )
    for ticker, sname, level, direction, relation in assessments:
        c = await company(session, ticker) if ticker else None
        s = await sector(session, sname) if sname else None
        session.add(StockImpactAssessment(
            article_id=art.id, company_id=c.id if c else None, sector_id=s.id if s else None, direction=direction,
            impact_level=level, confidence=0.6, time_horizon=TimeHorizon.DAYS_1_3, reasoning="test",
            event_type=event, relation=relation, severity_score=0.6, evidence=[],
        ))  # fmt: skip
    if event:
        session.add(EventClassification(article_id=art.id, event_type=event, confidence=0.8,
                                        method=ClassificationMethod.RULE, is_primary=True, matched_keywords=[]))  # fmt: skip
    mv = (await session.scalars(select(ModelVersion).where(ModelVersion.task == "sentiment"))).one()
    if score is not None:
        session.add(SentimentResult(article_id=art.id, model_version_id=mv.id, label=tone, confidence=0.9,
                                    prob_positive=0.1, prob_negative=0.8, prob_neutral=0.1, sentiment_score=score))  # fmt: skip
    await session.commit()
    return art


async def register(client, email="trader@example.com"):
    await client.post(
        "/api/v1/auth/register", json={"email": email, "password": "correct-horse-battery"}
    )
    token = (
        await client.post(
            "/api/v1/auth/token", data={"username": email, "password": "correct-horse-battery"}
        )
    ).json()
    return {"Authorization": f"Bearer {token['access_token']}"}


async def backdate_alerts(session, hours=2):
    for a in (await session.scalars(select(Alert))).all():
        a.created_at = utc_now() - timedelta(hours=hours)
    await session.commit()


def install_channels(client, **channels):
    svc = client.app.state.alert_service
    svc.channels = channels
    return channels


class TestWatchlistApi:
    async def test_requires_login(self, client):
        assert (await client.get("/api/v1/watchlists")).status_code == 401
        assert (await client.post("/api/v1/watchlists", json={"name": "x"})).status_code == 401

    async def test_create_list_add_remove(self, client, session):
        await setup_world(session)
        h = await register(client)
        r = await client.post("/api/v1/watchlists", headers=h,
                              json={"name": "  My   picks ", "tickers": ["tcs", "INFY", "tcs"], "sectors": ["banking"]})  # fmt: skip
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["name"] == "My picks"
        assert [(i["kind"], i["ticker"]) for i in body["items"]] == [
            ("stock", "INFY"),
            ("stock", "TCS"),
            ("sector", None),
        ]
        assert body["items"][-1]["sector"] == "banking"
        assert sorted(i["ticker"] for i in body["items"] if i["kind"] == "stock") == [
            "INFY",
            "TCS",
        ]  # de-duplicated
        wid = body["id"]

        added = await client.post(
            f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": "HDFCBANK"}
        )
        assert added.status_code == 201 and len(added.json()["items"]) == 4
        again = await client.post(
            f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": "HDFCBANK"}
        )
        assert len(again.json()["items"]) == 4  # adding twice is harmless
        hdfc = next(i for i in added.json()["items"] if i["ticker"] == "HDFCBANK")
        removed = await client.delete(f"/api/v1/watchlists/{wid}/items/{hdfc['id']}", headers=h)
        assert removed.status_code == 200 and len(removed.json()["items"]) == 3
        assert (
            await client.delete(f"/api/v1/watchlists/{wid}/items/{hdfc['id']}", headers=h)
        ).status_code == 404
        assert len((await client.get("/api/v1/watchlists", headers=h)).json()) == 1

    async def test_validation(self, client, session):
        await setup_world(session)
        h = await register(client)
        assert (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "a", "tickers": ["NOPE"]}
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "a", "sectors": ["nothing"]}
            )
        ).status_code == 422
        assert (
            await client.post("/api/v1/watchlists", headers=h, json={"name": "   "})
        ).status_code == 422
        wid = (await client.post("/api/v1/watchlists", headers=h, json={"name": "a"})).json()["id"]
        dup = await client.post("/api/v1/watchlists", headers=h, json={"name": "A"})
        assert dup.status_code == 409 and dup.json()["error"]["code"] == "watchlist_exists"
        both = await client.post(
            f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": "TCS", "sector": "it"}
        )
        assert both.status_code == 422
        assert (
            await client.post(f"/api/v1/watchlists/{wid}/items", headers=h, json={})
        ).status_code == 422
        assert (
            await client.patch(f"/api/v1/watchlists/{wid}", headers=h, json={"name": " "})
        ).status_code == 422
        assert (
            await client.post(f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": " "})
        ).status_code == 422
        assert (
            await client.post("/api/v1/watchlists", headers=h, json={"name": "b", "sectors": [" "]})
        ).status_code == 422

    async def test_lists_are_private(self, client, session):
        await setup_world(session)
        alice, bob = (
            await register(client, "alice@example.com"),
            await register(client, "bob@example.com"),
        )
        wid = (
            await client.post(
                "/api/v1/watchlists", headers=alice, json={"name": "mine", "tickers": ["TCS"]}
            )
        ).json()["id"]
        assert (await client.get(f"/api/v1/watchlists/{wid}", headers=bob)).status_code == 404
        assert (await client.delete(f"/api/v1/watchlists/{wid}", headers=bob)).status_code == 404
        assert (
            await client.post(
                f"/api/v1/watchlists/{wid}/items", headers=bob, json={"ticker": "INFY"}
            )
        ).status_code == 404
        assert (await client.get("/api/v1/watchlists", headers=bob)).json() == []

    async def test_limits(self, make_client):
        client = await make_client(max_watchlists_per_user=1, max_items_per_watchlist=2)
        async with client.app.state.session_factory() as session:
            await setup_world(session)
        h = await register(client)
        assert (
            await client.post(
                "/api/v1/watchlists",
                headers=h,
                json={"name": "a", "tickers": ["TCS", "INFY", "ITC"]},
            )
        ).status_code == 422
        wid = (await client.post("/api/v1/watchlists", headers=h, json={"name": "a"})).json()["id"]
        assert (
            await client.post("/api/v1/watchlists", headers=h, json={"name": "b"})
        ).status_code == 422
        await client.post(f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": "TCS"})
        await client.post(f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": "INFY"})
        assert (
            await client.post(f"/api/v1/watchlists/{wid}/items", headers=h, json={"ticker": "ITC"})
        ).status_code == 422

    async def test_news_for_watched_stocks_and_sectors(self, client, session):
        await setup_world(session)
        h = await register(client)
        wid = (await client.post("/api/v1/watchlists", headers=h,
                                 json={"name": "w", "tickers": ["TCS"], "sectors": ["banking"]})).json()["id"]  # fmt: skip
        a = await make_news(session, title="TCS wins deal", companies={"TCS": 0.9})
        b = await make_news(session, title="Banks rally", sectors={"Banking": 0.8})
        await make_news(session, title="Infosys news", companies={"INFY": 0.9})
        await make_news(session, title="TCS passing mention", companies={"TCS": 0.2})
        await make_news(session, title="Sample TCS", companies={"TCS": 0.9}, sample=True)
        body = (await client.get(f"/api/v1/watchlists/{wid}/news", headers=h)).json()
        assert [i["id"] for i in body["items"]] == [b.id, a.id] and body["total"] == 2
        with_sample = (
            await client.get(f"/api/v1/watchlists/{wid}/news?include_sample=true", headers=h)
        ).json()
        assert with_sample["total"] == 3

    async def test_sentiment_history_flags_a_recent_change(self, client, session):
        await setup_world(session)
        h = await register(client)
        wid = (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "w", "tickers": ["TCS", "INFY"]}
            )
        ).json()["id"]
        for hours, score in (
            (72, 30),
            (96, 40),
            (120, 35),
            (3, -50),
            (5, -60),
        ):  # TCS turns negative
            await make_news(session, companies={"TCS": 0.9}, score=score, hours_ago=hours)
        await make_news(
            session, companies={"INFY": 0.9}, score=10, hours_ago=2
        )  # too little to compare
        body = (await client.get(f"/api/v1/watchlists/{wid}/sentiment", headers=h)).json()
        tcs = next(i for i in body["items"] if i["subject"] == "TCS")
        assert tcs["recent_articles"] == 2 and tcs["baseline_articles"] == 3
        assert tcs["change"] == pytest.approx(-90.0, abs=0.1) and tcs["flagged"] is True
        assert tcs["timeline"]["article_count"] == 5 and len(tcs["timeline"]["daily"]) >= 3
        infy = next(i for i in body["items"] if i["subject"] == "INFY")
        assert (
            infy["change"] is None and infy["flagged"] is False
        )  # not enough articles to claim a change
        assert "not a price signal" in body["note"]

    async def test_deleting_a_watchlist_removes_its_alerts(self, client, session):
        await setup_world(session)
        h = await register(client)
        wid = (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "w", "tickers": ["TCS"]}
            )
        ).json()["id"]
        r = await client.post("/api/v1/alerts", headers=h, json={"name": "a", "trigger_type": "watchlist_news",
                                                                 "channels": ["websocket"], "watchlist_id": wid})  # fmt: skip
        assert r.status_code == 201
        assert (await client.delete(f"/api/v1/watchlists/{wid}", headers=h)).status_code == 204
        assert (await client.get("/api/v1/alerts", headers=h)).json() == []


class TestAlertApi:
    async def test_diagnostic_sends_are_throttled(self, client):
        h = await register(client)
        channel = RecordingChannel("email")
        install_channels(client, email=channel)
        for _ in range(5):
            r = await client.post("/api/v1/alerts/test", headers=h, json={"channels": ["email"]})
            assert r.status_code == 200
        limited = await client.post("/api/v1/alerts/test", headers=h, json={"channels": ["email"]})
        assert limited.status_code == 429 and "retry-after" in limited.headers
        assert len(channel.sent) == 5

    async def test_create_and_validate(self, client, session):
        await setup_world(session)
        h = await register(client)
        ok = await client.post("/api/v1/alerts", headers=h, json={"name": "big", "trigger_type": "high_impact_news",
                                                                  "channels": ["websocket", "email", "websocket"]})  # fmt: skip
        assert ok.status_code == 201 and ok.json()["channels"] == ["websocket", "email"]
        assert ok.json()["is_active"] is True and ok.json()["last_triggered_at"] is None

        def post(**kw):
            return client.post(
                "/api/v1/alerts", headers=h, json={"name": "x", "channels": ["email"], **kw}
            )

        assert (await post(trigger_type="watchlist_news")).status_code == 422  # needs a watchlist
        assert (
            await post(trigger_type="sentiment_change", min_impact_level="High", watchlist_id=1)
        ).status_code == 422
        assert (
            await post(trigger_type="high_impact_news", sentiment_change_threshold=10)
        ).status_code == 422
        assert (await post(trigger_type="nonsense")).status_code == 422
        assert (await post(trigger_type="high_impact_news", channels=[])).status_code == 422
        assert (await post(trigger_type="high_impact_news", watchlist_id=999)).status_code == 404
        tg = await post(trigger_type="high_impact_news", channels=["telegram"])
        assert tg.status_code == 422 and tg.json()["error"]["code"] == "telegram_not_linked"

    async def test_telegram_after_linking_chat_id(self, client, session):
        await setup_world(session)
        h = await register(client)
        assert (
            await client.patch(
                "/api/v1/auth/me", headers=h, json={"telegram_chat_id": "not valid!"}
            )
        ).status_code == 422
        me = await client.patch(
            "/api/v1/auth/me", headers=h, json={"telegram_chat_id": "123456789"}
        )
        assert me.status_code == 200 and me.json()["telegram_chat_id"] == "123456789"
        r = await client.post(
            "/api/v1/alerts",
            headers=h,
            json={"name": "t", "trigger_type": "high_impact_news", "channels": ["telegram"]},
        )
        assert r.status_code == 201
        assert (
            await client.patch("/api/v1/auth/me", headers=h, json={"telegram_chat_id": None})
        ).json()["telegram_chat_id"] is None

    async def test_update_pause_delete_and_privacy(self, client, session):
        await setup_world(session)
        h, other = await register(client), await register(client, "other@example.com")
        aid = (
            await client.post(
                "/api/v1/alerts",
                headers=h,
                json={"name": "a", "trigger_type": "high_impact_news", "channels": ["email"]},
            )
        ).json()["id"]
        patched = await client.patch(
            f"/api/v1/alerts/{aid}",
            headers=h,
            json={"is_active": False, "min_impact_level": "Moderate", "cooldown_minutes": 30},
        )
        assert (
            patched.json()["is_active"] is False
            and patched.json()["min_impact_level"] == "Moderate"
        )
        assert (
            await client.patch(
                f"/api/v1/alerts/{aid}", headers=h, json={"sentiment_change_threshold": 20}
            )
        ).status_code == 422
        assert (
            await client.patch(f"/api/v1/alerts/{aid}", headers=other, json={"is_active": True})
        ).status_code == 404
        assert (await client.delete(f"/api/v1/alerts/{aid}", headers=other)).status_code == 404
        assert (await client.delete(f"/api/v1/alerts/{aid}", headers=h)).status_code == 204
        assert (await client.get("/api/v1/alerts", headers=h)).json() == []

    async def test_alert_limit(self, make_client):
        client = await make_client(max_alerts_per_user=1)
        h = await register(client)
        body = {"name": "a", "trigger_type": "high_impact_news", "channels": ["email"]}
        assert (await client.post("/api/v1/alerts", headers=h, json=body)).status_code == 201
        assert (await client.post("/api/v1/alerts", headers=h, json=body)).status_code == 422

    async def test_test_notification_reports_each_channel(self, client, session):
        await setup_world(session)
        h = await register(client)
        install_channels(client, email=RecordingChannel("email", DeliveryStatus.SKIPPED, "SMTP_HOST / SMTP_FROM are not configured"),
                         websocket=RecordingChannel("websocket"))  # fmt: skip
        r = await client.post(
            "/api/v1/alerts/test", headers=h, json={"channels": ["email", "websocket"]}
        )
        by = {x["channel"]: x for x in r.json()["results"]}
        assert (
            by["email"]["status"] == "skipped"
            and "SMTP" in by["email"]["detail"]
            and by["websocket"]["status"] == "sent"
        )


class TestEvaluation:
    async def test_resume_pending_channels_and_keep_events_private(
        self, client, session, monkeypatch
    ):
        await setup_world(session)
        h = await register(client)
        other = await register(client, "other@example.com")
        ws, mail = RecordingChannel("websocket"), RecordingChannel("email")
        install_channels(client, websocket=ws, email=mail)
        aid = await self._rule(client, session, h)
        await make_news(
            session, assessments=[(None, "Banking", ImpactLevel.HIGH, Direction.MIXED, "sector")]
        )
        svc = client.app.state.alert_service
        original = AlertRepository.claim_delivery

        async def stop_before_second(repo, delivery_id):
            if ws.sent:
                raise RuntimeError("interrupted")
            return await original(repo, delivery_id)

        with monkeypatch.context() as patch:
            patch.setattr(AlertRepository, "claim_delivery", stop_before_second)
            with pytest.raises(RuntimeError, match="interrupted"):
                await svc.analyze_pending(session)
        assert len(ws.sent) == 1 and not mail.sent
        async with client.app.state.session_factory() as restarted:
            stats = await svc.analyze_pending(restarted)
        assert stats.events_created == 0 and stats.deliveries == {"email:sent": 1}
        assert len(ws.sent) == len(mail.sent) == 1
        event = (await client.get("/api/v1/alerts/events", headers=h)).json()["items"][0]
        assert all(d["status"] == "sent" for d in event["deliveries"])
        assert (await client.get("/api/v1/alerts/events", headers=other)).json()["total"] == 0
        assert (
            await client.post(f"/api/v1/alerts/events/{event['id']}/read", headers=other)
        ).status_code == 404
        assert (await client.post("/api/v1/alerts/events/read-all", headers=other)).json()[
            "marked_read"
        ] == 0
        assert (await client.delete(f"/api/v1/alerts/{aid}", headers=h)).status_code == 204
        assert await session.scalar(select(AlertEvent.id)) is None
        assert await session.scalar(select(AlertDelivery.id)) is None

    async def test_cooldown_sends_only_newest_match_and_never_replays(self, client, session):
        await setup_world(session)
        h = await register(client)
        ws = RecordingChannel("websocket")
        install_channels(client, websocket=ws)
        await self._rule(client, session, h, channels=["websocket"], cooldown_minutes=30)
        high = [(None, "IT", ImpactLevel.HIGH, Direction.BULLISH, "sector")]
        await make_news(session, minutes_ago=10, assessments=high)
        latest = await make_news(session, minutes_ago=2, assessments=high)
        svc = client.app.state.alert_service
        run = await svc.analyze_pending(session)
        assert run.events_created == run.events_suppressed == 1
        assert ws.sent[0][1].payload["article_id"] == latest.id
        await make_news(session, minutes_ago=1, assessments=high)
        assert (await svc.analyze_pending(session)).events_suppressed == 1
        svc.clock = lambda: utc_now() + timedelta(hours=1)
        assert (await svc.analyze_pending(session)).events_created == 0
        assert len(ws.sent) == 1

    async def test_sector_sentiment_threshold_and_lookahead(self, client, session):
        await setup_world(session)
        h = await register(client)
        wid = (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "it", "sectors": ["it"]}
            )
        ).json()["id"]
        aid = await self._rule(
            client,
            session,
            h,
            backdate_hours=12,
            trigger_type="sentiment_change",
            watchlist_id=wid,
            min_abs_sentiment_score=70,
            channels=["websocket"],
        )
        for hours, score in [(80, 20), (65, 20), (40, 20), (4, -40), (2, -40), (-1, 90)]:
            await make_news(session, sectors={"IT": 0.8}, hours_ago=hours, score=score)
        path = f"/api/v1/watchlists/{wid}/sentiment"
        item = (await client.get(path, headers=h)).json()["items"][0]
        assert item["change"] == -60 and item["flagged"] and item["timeline"]["article_count"] == 5
        svc = client.app.state.alert_service
        assert (await svc.analyze_pending(session)).events_created == 0
        await client.patch(f"/api/v1/alerts/{aid}", headers=h, json={"min_abs_sentiment_score": 40})
        assert (await svc.analyze_pending(session)).events_created == 1
        event = (await client.get("/api/v1/alerts/events", headers=h)).json()["items"][0]
        assert event["payload"]["subject"] == "IT" and event["payload"]["change"] == -60

    async def _rule(self, client, session, h, backdate_hours=2, **body):
        body = {
            "name": "rule",
            "trigger_type": "high_impact_news",
            "channels": ["websocket", "email"],
            **body,
        }
        r = await client.post("/api/v1/alerts", headers=h, json=body)
        assert r.status_code == 201, r.text
        await backdate_alerts(session, backdate_hours)
        return r.json()["id"]

    async def _evaluate(self, client, admin_headers):
        r = await client.post("/api/v1/alerts/evaluate", headers=admin_headers)
        assert r.status_code == 200, r.text
        return r.json()

    async def test_high_impact_news_creates_one_event_and_delivers(
        self, client, session, admin_token
    ):
        await setup_world(session)
        h = await register(client)
        ws, email = RecordingChannel("websocket"), RecordingChannel("email")
        install_channels(client, websocket=ws, email=email)
        await self._rule(client, session, h)
        await make_news(session, title="RBI cuts repo rate", source="rbi", event=EventType.RBI_MONETARY_POLICY,
                        assessments=[(None, "Banking", ImpactLevel.HIGH, Direction.MIXED, "direct")])  # fmt: skip
        await make_news(
            session,
            title="Minor thing",
            assessments=[(None, "IT", ImpactLevel.LOW, Direction.BULLISH, "direct")],
        )
        admin = {"Authorization": f"Bearer {admin_token}"}
        run = await self._evaluate(client, admin)
        assert run["events_created"] == 1 and run["deliveries"] == {
            "websocket:sent": 1,
            "email:sent": 1,
        }
        assert len(ws.sent) == 1 and len(email.sent) == 1
        to, n = ws.sent[0]
        assert to.email == "trader@example.com" and n.title.startswith(
            "High-impact news: RBI cuts repo rate"
        )
        assert n.severity == "High" and n.payload["is_estimate"] is True and "event_id" in n.payload

        again = await self._evaluate(client, admin)  # idempotent
        assert again["events_created"] == 0 and len(ws.sent) == 1
        events = (await client.get("/api/v1/alerts/events", headers=h)).json()
        assert events["total"] == 1
        ev = events["items"][0]
        assert ev["severity"] == "High" and ev["alert_name"] == "rule" and ev["read_at"] is None
        assert {d["channel"]: d["status"] for d in ev["deliveries"]} == {
            "websocket": "sent",
            "email": "sent",
        }

    async def test_read_state(self, client, session, admin_token):
        await setup_world(session)
        h = await register(client)
        install_channels(
            client, websocket=RecordingChannel("websocket"), email=RecordingChannel("email")
        )
        await self._rule(client, session, h)
        for _ in range(2):
            await make_news(
                session,
                assessments=[(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")],
            )
        await self._evaluate(client, {"Authorization": f"Bearer {admin_token}"})
        unread = (await client.get("/api/v1/alerts/events?unread_only=true", headers=h)).json()
        assert unread["total"] == 2
        one = await client.post(f"/api/v1/alerts/events/{unread['items'][0]['id']}/read", headers=h)
        assert one.status_code == 200 and one.json()["read_at"] is not None
        assert (await client.get("/api/v1/alerts/events?unread_only=true", headers=h)).json()[
            "total"
        ] == 1
        assert (await client.post("/api/v1/alerts/events/read-all", headers=h)).json() == {
            "marked_read": 1
        }
        assert (await client.post("/api/v1/alerts/events/9999/read", headers=h)).status_code == 404

    async def test_news_older_than_the_rule_or_the_age_limit_never_alerts(
        self, client, session, admin_token
    ):
        await setup_world(session)
        h = await register(client)
        ws = RecordingChannel("websocket")
        install_channels(client, websocket=ws)
        r = await client.post(
            "/api/v1/alerts",
            headers=h,
            json={"name": "a", "trigger_type": "high_impact_news", "channels": ["websocket"]},
        )
        assert r.status_code == 201
        high = [(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")]
        await make_news(
            session, assessments=high, minutes_ago=30
        )  # published before the rule existed
        admin = {"Authorization": f"Bearer {admin_token}"}
        assert (await self._evaluate(client, admin))["events_created"] == 0
        await make_news(session, assessments=high, minutes_ago=-1)  # future-dated news must wait
        assert (await self._evaluate(client, admin))["events_created"] == 0
        await make_news(
            session, assessments=high, minutes_ago=0
        )  # already published after creation
        assert (await self._evaluate(client, admin))["events_created"] == 1 and len(ws.sent) == 1

    async def test_news_older_than_the_age_limit_never_alerts(self, client, session, admin_token):
        await setup_world(session)
        h = await register(client)
        ws = RecordingChannel("websocket")
        install_channels(client, websocket=ws)
        await self._rule(client, session, h, channels=["websocket"])  # created 2 hours ago
        await backdate_alerts(session, hours=100)
        high = [(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")]
        await make_news(
            session, assessments=high, hours_ago=30
        )  # older than ALERT_MAX_ARTICLE_AGE_HOURS (24)
        admin = {"Authorization": f"Bearer {admin_token}"}
        assert (await self._evaluate(client, admin))["events_created"] == 0
        await make_news(session, assessments=high, minutes_ago=5)
        assert (await self._evaluate(client, admin))["events_created"] == 1 and len(ws.sent) == 1

    async def test_samples_unanalysed_and_duplicate_articles_are_ignored(
        self, client, session, admin_token
    ):
        await setup_world(session)
        h = await register(client)
        install_channels(
            client, websocket=RecordingChannel("websocket"), email=RecordingChannel("email")
        )
        await self._rule(client, session, h)
        high = [(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")]
        await make_news(session, assessments=high, sample=True)
        await make_news(session, assessments=high, analyzed=False)
        first = await make_news(session, assessments=high, minutes_ago=20)
        dup = await make_news(session, assessments=high, minutes_ago=10)
        dup.duplicate_of_id = first.id
        await session.commit()
        run = await self._evaluate(client, {"Authorization": f"Bearer {admin_token}"})
        assert run["events_created"] == 1 and run["articles_considered"] == 1

    async def test_cooldown_and_flood_guard(self, make_client):
        client = await make_client(alert_max_events_per_run=2)
        async with client.app.state.session_factory() as session:
            await setup_world(session)
            h = await register(client)
            ch = RecordingChannel("websocket")
            install_channels(client, websocket=ch)
            await self._rule(client, session, h, channels=["websocket"])
            high = [(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")]
            for i in range(4):
                await make_news(session, assessments=high, minutes_ago=10 + i)
            stats = await client.app.state.alert_service.analyze_pending(session)
            assert (stats.events_created, stats.events_suppressed) == (2, 2) and len(ch.sent) == 2
            events = (await client.get("/api/v1/alerts/events", headers=h)).json()["items"]
            assert sum(1 for e in events if e["suppressed"]) == 2
            assert all(
                e["deliveries"] == [] for e in events if e["suppressed"]
            )  # recorded, never sent
            again = await client.app.state.alert_service.analyze_pending(session)
            assert again.events_created == 0  # suppressed ones do not come back

            aid = (await client.get("/api/v1/alerts", headers=h)).json()[0]["id"]
            await client.patch(f"/api/v1/alerts/{aid}", headers=h, json={"cooldown_minutes": 60})
            await make_news(session, assessments=high, minutes_ago=1)
            assert (
                await client.app.state.alert_service.analyze_pending(session)
            ).events_created == 0  # cooling down

    async def test_watchlist_news_rule(self, client, session, admin_token):
        await setup_world(session)
        h = await register(client)
        ch = RecordingChannel("websocket")
        install_channels(client, websocket=ch)
        wid = (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "w", "tickers": ["TCS"]}
            )
        ).json()["id"]
        await self._rule(
            client,
            session,
            h,
            trigger_type="watchlist_news",
            channels=["websocket"],
            watchlist_id=wid,
        )
        await make_news(session, title="Infosys wins deal", companies={"INFY": 0.9})
        await make_news(session, title="TCS announces buyback", companies={"TCS": 0.9})
        run = await self._evaluate(client, {"Authorization": f"Bearer {admin_token}"})
        assert run["events_created"] == 1 and "TCS announces buyback" in ch.sent[0][1].title

    async def test_other_triggers_end_to_end(self, client, session, admin_token):
        await setup_world(session)
        h = await register(client)
        ch = RecordingChannel("websocket")
        install_channels(client, websocket=ch)
        for trigger in ("regulatory_announcement", "earnings_announcement", "global_event"):
            await self._rule(
                client, session, h, name=trigger, trigger_type=trigger, channels=["websocket"]
            )
        await make_news(
            session,
            title="SEBI tightens F&O rules",
            source="sebi",
            event=EventType.REGULATORY_ACTION,
        )
        await make_news(
            session,
            title="Infosys Q3 profit rises",
            event=EventType.QUARTERLY_RESULTS,
            companies={"INFY": 0.9},
        )
        await make_news(session, title="Fed holds rates", source="fed", event=EventType.US_FED_POLICY,
                        assessments=[(None, "Banking", ImpactLevel.MODERATE, Direction.MIXED, "direct")])  # fmt: skip
        await make_news(session, title="Cricket result")
        run = await self._evaluate(client, {"Authorization": f"Bearer {admin_token}"})
        assert run["events_created"] == 3
        titles = sorted(n.title.split(":")[0] for _, n in ch.sent)
        assert titles == ["Earnings / results", "Global event", "Regulatory announcement"]

    async def test_sentiment_change_rule(self, client, session, admin_token):
        await setup_world(session)
        h = await register(client)
        ch = RecordingChannel("websocket")
        install_channels(client, websocket=ch)
        wid = (
            await client.post(
                "/api/v1/watchlists", headers=h, json={"name": "w", "tickers": ["TCS", "INFY"]}
            )
        ).json()["id"]
        await self._rule(
            client,
            session,
            h,
            backdate_hours=10,
            trigger_type="sentiment_change",
            channels=["websocket"],
            watchlist_id=wid,
        )
        for hours, score in ((72, 30), (96, 40), (120, 35), (3, -50), (5, -60)):
            await make_news(session, companies={"TCS": 0.9}, score=score, hours_ago=hours)
        await make_news(
            session, companies={"INFY": 0.9}, score=-80, hours_ago=2
        )  # one article is not a trend
        admin = {"Authorization": f"Bearer {admin_token}"}
        run = await self._evaluate(client, admin)
        assert run["events_created"] == 1
        n = ch.sent[0][1]
        assert n.title.startswith("Sentiment change: TCS worsened") and "not a price move" in n.body
        assert (await self._evaluate(client, admin))[
            "events_created"
        ] == 0  # once per subject per day

    async def test_a_crashing_or_unconfigured_channel_does_not_stop_the_others(
        self, client, session, admin_token
    ):
        await setup_world(session)
        h = await register(client)
        ws = RecordingChannel("websocket")
        install_channels(client, websocket=ws, email=CrashingChannel())
        await client.patch("/api/v1/auth/me", headers=h, json={"telegram_chat_id": "123456"})
        await self._rule(client, session, h, channels=["email", "websocket", "telegram"])
        await make_news(
            session, assessments=[(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")]
        )
        run = await self._evaluate(client, {"Authorization": f"Bearer {admin_token}"})
        assert run["deliveries"] == {"email:failed": 1, "websocket:sent": 1, "telegram:skipped": 1}
        ev = (await client.get("/api/v1/alerts/events", headers=h)).json()["items"][0]
        assert {d["channel"]: d["status"] for d in ev["deliveries"]} == {
            "email": "failed",
            "websocket": "sent",
            "telegram": "skipped",
        }

    async def test_inactive_rules_and_users_are_ignored(self, client, session, admin_token):
        await setup_world(session)
        h = await register(client)
        ch = RecordingChannel("websocket")
        install_channels(client, websocket=ch)
        aid = await self._rule(client, session, h, channels=["websocket"])
        await client.patch(f"/api/v1/alerts/{aid}", headers=h, json={"is_active": False})
        await make_news(
            session, assessments=[(None, "Banking", ImpactLevel.HIGH, Direction.BULLISH, "direct")]
        )
        run = await self._evaluate(client, {"Authorization": f"Bearer {admin_token}"})
        assert run["rules"] == 0 and run["events_created"] == 0

    async def test_evaluate_requires_superuser(self, client, session):
        await setup_world(session)
        h = await register(client)
        assert (await client.post("/api/v1/alerts/evaluate", headers=h)).status_code == 403
        assert (await client.post("/api/v1/alerts/evaluate")).status_code == 401


def test_settings_defaults_are_sane():
    s = make_settings()
    assert (
        s.alert_max_article_age_hours >= 1
        and s.telegram_bot_token is None
        and s.ws_broadcast_min_level == "High"
    )


async def test_scheduler_from_mock_feed_to_watchlist_and_alert(client, session):
    state = client.app.state
    await seed_reference_data(session)
    await session.commit()
    h = await register(client)
    watch = await client.post(
        "/api/v1/watchlists", headers=h, json={"name": "Tech", "tickers": ["TCS"]}
    )
    wid = watch.json()["id"]
    rule = await client.post(
        "/api/v1/alerts",
        headers=h,
        json={
            "name": "Results",
            "watchlist_id": wid,
            "trigger_type": "earnings_announcement",
            "channels": ["websocket"],
        },
    )
    assert rule.status_code == 201
    await backdate_alerts(session)
    feed = rss_xml(
        [
            (
                "TCS reports quarterly profit above estimates",
                "https://news.test/results",
                utc_now() - timedelta(minutes=1),
            )
        ]
    )
    http = make_http(lambda req: httpx.Response(200, text=feed))
    scheduler = NewsScheduler(
        state.session_factory,
        make_service(state.settings, http),
        None,
        entities=state.entity_service,
        events=state.event_service,
        sentiment=state.sentiment_service,
        impact=state.impact_service,
        alerts=state.alert_service,
    )
    try:
        await scheduler._run("rss-markets", 60)
        await scheduler._run("rss-markets", 60)
    finally:
        await http.aclose()
    news = (await client.get(f"/api/v1/watchlists/{wid}/news", headers=h)).json()
    events = (await client.get("/api/v1/alerts/events", headers=h)).json()
    assert news["total"] == events["total"] == 1
    assert news["items"][0]["id"] == events["items"][0]["article_id"]
    assert events["items"][0]["deliveries"][0]["status"] == "skipped"
    assert events["items"][0]["payload"]["tickers"] == ["TCS"]
    assert (await client.delete(f"/api/v1/watchlists/{wid}", headers=h)).status_code == 204
    assert (await client.get("/api/v1/alerts/events", headers=h)).json()["total"] == 0

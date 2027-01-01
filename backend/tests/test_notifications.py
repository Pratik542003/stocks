import smtplib
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.models.enums import DeliveryStatus, EventType, ImpactLevel
from app.services.impact.engine import LEVEL_RANK
from app.services.notifications.channels import EmailChannel, Recipient, TelegramChannel
from app.services.notifications.matching import evaluate_article, sentiment_hit, sentiment_shift
from app.services.notifications.types import (
    ArticleFacts,
    AssessmentFact,
    Notification,
    RuleSnapshot,
    Scope,
)
from tests.conftest import make_settings

NOW = datetime(2026, 12, 31, 6, 0, tzinfo=UTC)
TCS, INFY, HDFC = 1, 2, 3
IT, BANKING, AUTO = 10, 11, 12


def facts(**kw) -> ArticleFacts:
    base = dict(
        id=1,
        title="RBI cuts repo rate by 25 bps",
        url="https://example.com/a",
        source_slug="rbi",
        source_name="Reserve Bank of India",
        published_at=NOW,
        tone="Negative",
        sentiment_score=-40.0,
        primary_event=EventType.RBI_MONETARY_POLICY,
        tickers={TCS: "TCS", INFY: "INFY", HDFC: "HDFCBANK"},
        sector_names={IT: "IT", BANKING: "Banking", AUTO: "Automobile"},
    )
    base.update(kw)
    return ArticleFacts(**base)


def assess(
    company=None, sector=None, level=ImpactLevel.HIGH, relation="direct", direction="Bullish"
):
    return AssessmentFact(company, sector, level, LEVEL_RANK[level], direction, relation)


def rule(trigger, **kw) -> RuleSnapshot:
    base = dict(
        id=1,
        trigger=trigger,
        min_rank=None,
        min_abs_sentiment=None,
        sentiment_change=None,
        watchlist_id=None,
    )
    base.update(kw)
    return RuleSnapshot(**base)


def check(r, f, scope=None):
    return evaluate_article(r, f, scope, min_company=0.5, min_sector=0.5)


class TestHighImpact:
    def test_fires_at_or_above_the_default_high_level(self):
        f = facts(
            assessments=[
                assess(sector=BANKING, level=ImpactLevel.HIGH),
                assess(sector=AUTO, level=ImpactLevel.LOW),
            ]
        )
        hit = check(rule("high_impact_news"), f)
        assert hit is not None and hit.severity == ImpactLevel.HIGH
        assert hit.dedupe_key == "article:1" and hit.payload["is_estimate"] is True
        assert "model estimate" in hit.message and "not investment advice" in hit.message.lower()

    def test_below_threshold_does_not_fire_and_threshold_is_configurable(self):
        f = facts(assessments=[assess(sector=BANKING, level=ImpactLevel.MODERATE)])
        assert check(rule("high_impact_news"), f) is None
        low = rule("high_impact_news", min_rank=LEVEL_RANK[ImpactLevel.MODERATE])
        assert check(low, f) is not None

    def test_watchlist_scope_restricts_to_items_on_the_list(self):
        f = facts(assessments=[assess(company=TCS), assess(sector=BANKING)])
        assert (
            check(rule("high_impact_news"), f, Scope(frozenset({INFY}), frozenset({AUTO}))) is None
        )
        assert check(rule("high_impact_news"), f, Scope(frozenset({TCS}), frozenset())) is not None
        assert (
            check(rule("high_impact_news"), f, Scope(frozenset(), frozenset({BANKING}))) is not None
        )

    def test_sentiment_floor_needs_a_score(self):
        f = facts(assessments=[assess(sector=BANKING)], sentiment_score=20.0)
        assert check(rule("high_impact_news", min_abs_sentiment=30), f) is None
        assert (
            check(
                rule("high_impact_news", min_abs_sentiment=30),
                facts(assessments=[assess(sector=BANKING)], sentiment_score=-55.0),
            )
            is not None
        )
        unscored = facts(assessments=[assess(sector=BANKING)], sentiment_score=None)
        assert (
            check(rule("high_impact_news", min_abs_sentiment=30), unscored) is None
        )  # cannot verify, so no alert


class TestWatchlistNews:
    SCOPE = Scope(frozenset({TCS}), frozenset({BANKING}))

    def test_needs_a_watchlist(self):
        assert check(rule("watchlist_news"), facts(companies={TCS: 0.9})) is None

    def test_company_mention_above_relevance_fires(self):
        hit = check(rule("watchlist_news", watchlist_id=1), facts(companies={TCS: 0.8}), self.SCOPE)
        assert hit is not None and "TCS" in hit.message and hit.company_id == TCS

    def test_weak_mention_and_unwatched_company_do_not_fire(self):
        r = rule("watchlist_news", watchlist_id=1)
        assert check(r, facts(companies={TCS: 0.3}), self.SCOPE) is None
        assert check(r, facts(companies={INFY: 0.95}), self.SCOPE) is None

    def test_sector_tag_fires(self):
        hit = check(
            rule("watchlist_news", watchlist_id=1), facts(sectors={BANKING: 0.7}), self.SCOPE
        )
        assert hit is not None and "Banking" in hit.message

    def test_sector_only_estimates_for_a_watched_stock_do_not_count_as_stock_news(self):
        f = facts(assessments=[assess(company=TCS, relation="sector")])
        assert check(rule("watchlist_news", watchlist_id=1), f, self.SCOPE) is None


class TestOtherTriggers:
    @pytest.mark.parametrize(
        "trigger", ["watchlist_news", "earnings_announcement", "regulatory_announcement"]
    )
    def test_minimum_impact_applies_only_to_watched_items(self, trigger):
        f = facts(
            primary_event=EventType.QUARTERLY_RESULTS,
            companies={TCS: 0.9},
            assessments=[assess(company=INFY), assess(company=TCS, level=ImpactLevel.LOW)],
        )
        scope = Scope(frozenset({TCS}), frozenset())
        assert (
            check(rule(trigger, watchlist_id=1, min_rank=LEVEL_RANK[ImpactLevel.HIGH]), f, scope)
            is None
        )
        assert check(rule(trigger, watchlist_id=1), f, scope).severity == ImpactLevel.LOW

    def test_sector_earnings_and_relevance_floors(self):
        f = facts(
            primary_event=EventType.CORPORATE_EARNINGS,
            companies={TCS: 0.9},
            company_sectors={TCS: IT},
            assessments=[assess(company=TCS, sector=IT)],
        )
        scope = Scope(frozenset(), frozenset({IT}))
        assert check(rule("earnings_announcement"), f, scope).company_id == TCS
        assert (
            check(rule("earnings_announcement"), f, Scope(frozenset(), frozenset({BANKING})))
            is None
        )
        f.companies[TCS] = 0.1
        assert check(rule("watchlist_news"), f, Scope(frozenset({TCS}), frozenset())) is None

    def test_regulatory_by_source_or_event(self):
        r = rule("regulatory_announcement")
        assert check(r, facts(source_slug="sebi", primary_event=None)) is not None
        assert (
            check(r, facts(source_slug="rss-markets", primary_event=EventType.REGULATORY_ACTION))
            is not None
        )
        assert (
            check(r, facts(source_slug="fed", primary_event=EventType.US_FED_POLICY)) is None
        )  # the Fed is a global event
        assert check(r, facts(source_slug="rss-markets", primary_event=EventType.ORDER_WIN)) is None

    def test_regulatory_with_watchlist_needs_something_watched(self):
        r = rule("regulatory_announcement", watchlist_id=1)
        scope = Scope(frozenset({TCS}), frozenset())
        assert check(r, facts(), scope) is None
        assert check(r, facts(companies={TCS: 0.9}), scope) is not None

    def test_earnings_needs_a_named_company(self):
        r = rule("earnings_announcement")
        f = facts(
            primary_event=EventType.QUARTERLY_RESULTS,
            source_slug="rss-markets",
            companies={TCS: 0.9},
        )
        hit = check(r, f)
        assert hit is not None and hit.company_id == TCS
        assert check(r, facts(primary_event=EventType.QUARTERLY_RESULTS, companies={})) is None
        assert check(r, facts(primary_event=EventType.ORDER_WIN, companies={TCS: 0.9})) is None
        assert check(r, f, Scope(frozenset({INFY}), frozenset())) is None

    def test_global_event_needs_event_type_and_estimated_impact(self):
        r = rule("global_event")
        fed = facts(
            primary_event=EventType.US_FED_POLICY,
            source_slug="fed",
            assessments=[assess(sector=BANKING, level=ImpactLevel.MODERATE)],
        )
        assert check(r, fed) is not None  # default floor for global events is Moderate
        assert (
            check(
                r,
                facts(
                    primary_event=EventType.US_FED_POLICY,
                    assessments=[assess(sector=BANKING, level=ImpactLevel.LOW)],
                ),
            )
            is None
        )
        assert (
            check(r, facts(primary_event=EventType.INFLATION, assessments=[assess(sector=BANKING)]))
            is None
        )

    def test_sentiment_change_is_not_decided_per_article(self):
        assert (
            check(
                rule("sentiment_change", watchlist_id=1),
                facts(),
                Scope(frozenset({TCS}), frozenset()),
            )
            is None
        )


class TestSentimentShift:
    @staticmethod
    def rows(scores, start=0):
        return [(NOW - timedelta(hours=start + i), 1.0, None, 0.9, s) for i, s in enumerate(scores)]

    def test_reports_change_between_windows(self):
        shift = sentiment_shift(
            self.rows([-50, -60]), self.rows([20, 30, 25], start=48), min_current=2, min_baseline=3
        )
        assert shift == {
            "current": -55.0,
            "baseline": 25.0,
            "change": -80.0,
            "current_articles": 2,
            "baseline_articles": 3,
        }

    def test_too_few_articles_means_no_claim(self):
        assert (
            sentiment_shift(
                self.rows([-90]), self.rows([20, 30, 25]), min_current=2, min_baseline=3
            )
            is None
        )
        assert (
            sentiment_shift(self.rows([-50, -60]), self.rows([20]), min_current=2, min_baseline=3)
            is None
        )

    def test_weights_matter(self):
        current = [(NOW, 3.0, None, 0.9, 50.0), (NOW, 1.0, None, 0.9, -50.0)]
        shift = sentiment_shift(
            current, self.rows([0, 0, 0], start=48), min_current=2, min_baseline=3
        )
        assert shift is not None and shift["current"] == 25.0

    def test_message_states_it_is_news_tone(self):
        shift = {
            "current": -55.0,
            "baseline": 25.0,
            "change": -80.0,
            "current_articles": 2,
            "baseline_articles": 3,
        }
        hit = sentiment_hit("TCS", "company", TCS, shift, "2026-12-31", 24)
        assert hit.dedupe_key == "sentiment:company:1:2026-12-31" and "worsened" in hit.title
        assert "not a price move" in hit.message


# --- channels ---------------------------------------------------------------------------------


def note(**kw):
    return Notification(
        **{
            "title": "High-impact news: <RBI> & co",
            "body": "Event: Interest Rates\nStocks: TCS",
            "url": "https://x.test/a?b=1&c=2",
            **kw,
        }
    )


TO = Recipient(user_id=1, email="user@example.com", telegram_chat_id="12345")


async def no_sleep(_):
    return None


class TestTelegram:
    async def test_telegram_requires_provider_confirmation(self):
        for body in ({"ok": False, "description": "token 123:SECRET"}, [], {}):
            result = await self.channel(lambda r, data=body: httpx.Response(200, json=data)).send(
                TO, note()
            )
            assert result.status == DeliveryStatus.FAILED
            assert "SECRET" not in result.detail

    def channel(self, handler, token="123:SECRET", **kw):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return TelegramChannel(token, client=client, sleep=no_sleep, **kw)

    async def test_sends_escaped_html(self):
        seen = {}

        def handler(request):
            seen["url"], seen["json"] = str(request.url), __import__("json").loads(request.content)
            return httpx.Response(200, json={"ok": True})

        result = await self.channel(handler).send(TO, note())
        assert result.status == DeliveryStatus.SENT
        assert (
            seen["url"].endswith("/bot123:SECRET/sendMessage")
            and seen["json"]["chat_id"] == "12345"
        )
        assert (
            "&lt;RBI&gt; &amp; co" in seen["json"]["text"] and seen["json"]["parse_mode"] == "HTML"
        )

    async def test_unconfigured_or_unlinked_is_skipped_with_a_reason(self):
        called = []
        ch = self.channel(lambda r: called.append(r) or httpx.Response(200), token=None)
        assert (await ch.send(TO, note())).status == DeliveryStatus.SKIPPED
        ch = self.channel(lambda r: called.append(r) or httpx.Response(200))
        no_chat = Recipient(1, "u@example.com", None)
        result = await ch.send(no_chat, note())
        assert result.status == DeliveryStatus.SKIPPED and "chat id" in result.detail and not called

    async def test_rate_limit_is_retried(self):
        calls = []

        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(
                    429, json={"description": "slow down", "parameters": {"retry_after": 1}}
                )
            return httpx.Response(200, json={"ok": True})

        result = await self.channel(handler).send(TO, note())
        assert result.status == DeliveryStatus.SENT and result.attempts == 2

    async def test_client_errors_are_not_retried_and_never_leak_the_token(self):
        calls = []

        def handler(request):
            calls.append(1)
            return httpx.Response(
                403, json={"description": "Forbidden: bot was blocked by the user"}
            )

        result = await self.channel(handler).send(TO, note())
        assert result.status == DeliveryStatus.FAILED and len(calls) == 1
        assert "blocked" in result.detail and "SECRET" not in result.detail

    async def test_network_failure_is_reported_after_retries_without_the_url(self):
        def handler(request):
            raise httpx.ConnectError("boom", request=request)

        result = await self.channel(handler, retries=2).send(TO, note())
        assert result.status == DeliveryStatus.FAILED and result.attempts == 3
        assert "SECRET" not in result.detail and "ConnectError" in result.detail


class FakeSMTP:
    sent: list = []
    fail_times = 0

    def __init__(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *a):
        pass

    def send_message(self, msg):
        if FakeSMTP.fail_times > 0:
            FakeSMTP.fail_times -= 1
            raise smtplib.SMTPServerDisconnected("gone")
        FakeSMTP.sent.append(msg)


class TestEmail:
    def setup_method(self):
        FakeSMTP.sent, FakeSMTP.fail_times = [], 0

    def channel(self, **settings):
        return EmailChannel(
            make_settings(smtp_host="smtp.test", smtp_from="alerts@test", **settings),
            smtp_factory=FakeSMTP,
        )

    async def test_sends_plain_text_with_sanitised_headers(self):
        result = await self.channel().send(TO, note(title="Alert\r\nBcc: evil@example.com"))
        assert result.status == DeliveryStatus.SENT
        msg = FakeSMTP.sent[0]
        assert "\n" not in msg["Subject"] and msg["Bcc"] is None and msg["To"] == "user@example.com"
        assert "https://x.test/a" in msg.get_content()

    async def test_unconfigured_is_skipped(self):
        result = await EmailChannel(make_settings()).send(TO, note())
        assert result.status == DeliveryStatus.SKIPPED and "SMTP" in result.detail

    async def test_one_transient_failure_is_retried_then_reported(self):
        FakeSMTP.fail_times = 1
        assert (await self.channel().send(TO, note())).attempts == 2
        FakeSMTP.fail_times = 5
        result = await self.channel().send(TO, note())
        assert result.status == DeliveryStatus.FAILED and "SMTPServerDisconnected" in result.detail


@pytest.mark.parametrize(
    "trigger",
    ["high_impact_news", "regulatory_announcement", "earnings_announcement", "global_event"],
)
def test_unscoped_rules_never_crash_on_empty_facts(trigger):
    assert check(rule(trigger), facts(primary_event=None, source_slug="x")) is None

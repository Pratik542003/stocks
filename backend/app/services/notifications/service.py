import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.timeutils import IST, to_utc_iso, utc_now
from app.models.enums import AlertTrigger, DeliveryStatus, ImpactLevel
from app.models.user import Alert, AlertDelivery, AlertEvent, User
from app.repositories.alerts import AlertRepository, WatchlistRepository
from app.services.impact.engine import LEVEL_RANK
from app.services.notifications.channels import Channel, Recipient
from app.services.notifications.hub import MarketHub
from app.services.notifications.matching import (
    SCOPED_TRIGGERS,
    evaluate_article,
    sentiment_hit,
    sentiment_shift,
)
from app.services.notifications.types import (
    ArticleFacts,
    DeliveryResult,
    Hit,
    Notification,
    RuleSnapshot,
    Scope,
)
from app.services.sentiment.aggregate import Row

logger = logging.getLogger(__name__)

DEDUPE_LOOKBACK = timedelta(days=2)


@dataclass(slots=True)
class AlertRunStats:
    rules: int = 0
    articles_considered: int = 0
    events_created: int = 0
    events_suppressed: int = 0
    deliveries: dict[str, int] = field(default_factory=dict)  # "<channel>:<status>" -> count
    news_broadcast: int = 0


class AlertService:
    """Evaluates alert rules against analysed news, stores the resulting events and delivers them.

    Each (rule, news item) has one durable event. Delivery jobs are claimed separately
    so an interrupted evaluation can resume without replaying completed sends.
    """

    def __init__(
        self,
        settings: Settings,
        hub: MarketHub,
        channels: dict[str, Channel],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.settings = settings
        self.hub = hub
        self.channels = channels
        self.clock = clock
        self._started_at = clock()
        self._evaluation_lock = asyncio.Lock()
        self._broadcast_seen: dict[int, datetime] = {}

    # ------------------------------------------------------------------------------------
    async def analyze_pending(
        self, session: AsyncSession, limit: int | None = None
    ) -> AlertRunStats:
        # Different source jobs can finish together, including on single-worker SQLite.
        async with self._evaluation_lock:
            return await self._run(session, limit)

    async def _run(self, session: AsyncSession, limit: int | None) -> AlertRunStats:
        now = self.clock()
        stats = AlertRunStats()
        repo = AlertRepository(session)
        since = now - timedelta(hours=self.settings.alert_max_article_age_hours)
        facts = await repo.recent_facts(
            since, until=now, include_sample=self.settings.alert_include_sample, limit=limit
        )
        stats.articles_considered = len(facts)

        rules = await repo.active_rules()
        stats.rules = len(rules)
        if rules:
            scopes = await repo.scopes(list({a.watchlist_id for a, _ in rules if a.watchlist_id}))
            existing = await repo.existing_keys(
                [a.id for a, _ in rules], min(since, now - DEDUPE_LOOKBACK)
            )
            watched = [
                scopes[a.watchlist_id]
                for a, _ in rules
                if a.trigger_type == AlertTrigger.SENTIMENT_CHANGE and a.watchlist_id in scopes
            ]
            sentiment = await self._sentiment_data(session, watched, now)
            for alert, user in rules:
                scope = scopes.get(alert.watchlist_id) if alert.watchlist_id else None
                await self._evaluate_rule(
                    session, alert, user, scope, facts, existing, now, stats, sentiment
                )
        stale_after = timedelta(seconds=max(600, 10 * self.settings.notification_timeout_seconds))
        pending = await repo.pending_deliveries(now - stale_after)
        await session.commit()  # events and queued channels are durable before any network I/O
        self._broadcast_seen = {k: v for k, v in self._broadcast_seen.items() if v >= since}
        stats.news_broadcast = await self._broadcast_news(facts)
        for delivery_id in pending:
            job = await repo.claim_delivery(delivery_id)
            await session.commit()
            if job is None:
                continue
            channel, event, alert, user = job
            if not alert.is_active or not user.is_active or channel not in alert.channels:
                result = DeliveryResult(
                    channel, DeliveryStatus.SKIPPED, "rule, user or channel disabled", 0
                )
            else:
                result = await self._dispatch(channel, event, alert, user)
            await repo.finish_delivery(delivery_id, result.status, result.attempts, result.detail)
            await session.commit()
            key = f"{channel}:{result.status.value}"
            stats.deliveries[key] = stats.deliveries.get(key, 0) + 1
        return stats

    # --- rule evaluation ---------------------------------------------------------------
    async def _evaluate_rule(
        self,
        session: AsyncSession,
        alert: Alert,
        user: User,
        scope: Scope | None,
        facts: list[ArticleFacts],
        existing: set[tuple[int, str]],
        now: datetime,
        stats: AlertRunStats,
        sentiment: dict[tuple[str, int], tuple[str, list[Row]]],
    ) -> None:
        trigger = alert.trigger_type.value
        if trigger in SCOPED_TRIGGERS and (
            scope is None or not (scope.company_ids or scope.sector_ids)
        ):
            return
        rule = RuleSnapshot(
            id=alert.id, trigger=trigger,
            min_rank=LEVEL_RANK[alert.min_impact_level] if alert.min_impact_level else None,
            min_abs_sentiment=alert.min_abs_sentiment_score, sentiment_change=alert.sentiment_change_threshold,
            watchlist_id=alert.watchlist_id,
        )  # fmt: skip
        hits: list[Hit] = []
        if trigger == AlertTrigger.SENTIMENT_CHANGE.value:
            hits = self._sentiment_hits(alert, rule, scope, now, sentiment)
        else:
            for f in facts:  # newest first
                if f.published_at < alert.created_at or (alert.id, f"article:{f.id}") in existing:
                    continue  # news from before the rule existed never alerts
                hit = evaluate_article(
                    rule, f, scope, min_company=self.settings.alert_min_company_relevance,
                    min_sector=self.settings.alert_min_sector_score,
                )  # fmt: skip
                if hit is not None:
                    hits.append(hit)
        hits = [h for h in hits if (alert.id, h.dedupe_key) not in existing]
        if not hits:
            return

        created = 0
        suppressed_here = 0
        cap = self.settings.alert_max_events_per_run
        if alert.cooldown_minutes:
            cooling = alert.last_triggered_at and now - alert.last_triggered_at < timedelta(
                minutes=alert.cooldown_minutes
            )
            cap = 0 if cooling else 1
        try:
            async with session.begin_nested():
                for i, hit in enumerate(hits):
                    suppressed = i >= cap  # flood guard: recorded in history, not sent
                    payload = dict(hit.payload)
                    if suppressed:
                        payload["suppressed"] = True
                        payload["suppression_reason"] = (
                            "cooldown" if alert.cooldown_minutes else "run_limit"
                        )
                    event = AlertEvent(
                        alert_id=alert.id, user_id=user.id, trigger_type=alert.trigger_type,
                        dedupe_key=hit.dedupe_key, article_id=hit.article_id, company_id=hit.company_id,
                        sector_id=hit.sector_id, title=hit.title, message=hit.message,
                        severity=hit.severity, payload=payload, created_at=now,
                    )  # fmt: skip
                    session.add(event)
                    existing.add((alert.id, hit.dedupe_key))
                    if suppressed:
                        suppressed_here += 1
                    else:
                        event.deliveries = [
                            AlertDelivery(channel=name, status=DeliveryStatus.PENDING, attempts=0)
                            for name in dict.fromkeys(alert.channels)
                        ]
                        created += 1
                await session.flush()
        except IntegrityError:
            keys = await AlertRepository(session).existing_keys([alert.id], alert.created_at)
            if not any((alert.id, hit.dedupe_key) in keys for hit in hits):
                raise
            logger.info("alert events already created elsewhere", extra={"alert_id": alert.id})
            return
        stats.events_created += created
        stats.events_suppressed += suppressed_here
        if created:
            alert.last_triggered_at = now
        if suppressed_here:
            logger.info(
                "alert delivery limited",
                extra={"alert_id": alert.id, "suppressed": suppressed_here},
            )

    async def _sentiment_data(
        self, session: AsyncSession, scopes: list[Scope], now: datetime
    ) -> dict[tuple[str, int], tuple[str, list[Row]]]:
        if not scopes:
            return {}
        s = self.settings
        repo = AlertRepository(session)
        companies = frozenset(c for scope in scopes for c in scope.company_ids)
        sectors = frozenset(i for scope in scopes for i in scope.sector_ids)
        since = now - timedelta(
            hours=s.alert_sentiment_window_hours, days=s.alert_sentiment_baseline_days
        )
        rows = await WatchlistRepository(session).sentiment_rows(
            Scope(companies, sectors),
            since,
            now,
            min_company=s.alert_min_company_relevance,
            min_sector=s.alert_min_sector_score,
            include_sample=s.alert_include_sample,
        )
        names = {
            "company": await repo.company_names(list(companies)),
            "sector": await repo.sector_names(list(sectors)),
        }
        return {key: (names[key[0]][key[1]], values) for key, values in rows.items()}

    def _sentiment_hits(
        self,
        alert: Alert,
        rule: RuleSnapshot,
        scope: Scope | None,
        now: datetime,
        sentiment: dict[tuple[str, int], tuple[str, list[Row]]],
    ) -> list[Hit]:
        assert scope is not None
        s = self.settings
        boundary = now - timedelta(hours=s.alert_sentiment_window_hours)
        threshold = rule.sentiment_change or s.alert_default_sentiment_change
        day = now.astimezone(IST).date().isoformat()
        subjects = [("company", cid) for cid in sorted(scope.company_ids)]
        subjects += [("sector", sid) for sid in sorted(scope.sector_ids)]
        out: list[Hit] = []
        for kind, subject_id in subjects:
            if (kind, subject_id) not in sentiment:
                continue
            name, rows = sentiment[kind, subject_id]
            current = [r for r in rows if r[0] >= boundary]
            if not any(r[0] >= alert.created_at and r[1] > 0 and r[4] is not None for r in current):
                continue  # report changes seen after the rule was created
            shift = sentiment_shift(
                current, [r for r in rows if r[0] < boundary],
                min_current=s.alert_sentiment_min_current, min_baseline=s.alert_sentiment_min_baseline,
            )  # fmt: skip
            if (
                shift is not None
                and abs(shift["change"]) >= threshold
                and abs(shift["current"]) >= (rule.min_abs_sentiment or 0)
            ):
                out.append(
                    sentiment_hit(
                        name, kind, subject_id, shift, day, s.alert_sentiment_window_hours
                    )
                )
        return out

    # --- delivery ----------------------------------------------------------------------
    @staticmethod
    def recipient(user: User) -> Recipient:
        return Recipient(user.id, user.email, user.telegram_chat_id)

    async def _dispatch(
        self, name: str, event: AlertEvent, alert: Alert, user: User
    ) -> DeliveryResult:
        notification = Notification(
            title=event.title,
            body=event.message,
            severity=event.severity.value if event.severity else None,
            url=event.payload.get("url"),
            payload={
                **event.payload,
                "event_id": event.id,
                "trigger": event.trigger_type.value,
                "alert_id": alert.id,
                "alert_name": alert.name,
            },  # fmt: skip
        )
        return await self._send(name, self.recipient(user), notification)

    async def _send(self, name: str, to: Recipient, notification: Notification) -> DeliveryResult:
        channel = self.channels.get(name)
        if channel is None:
            return DeliveryResult(name, DeliveryStatus.SKIPPED, "unknown channel")
        try:
            return await channel.send(to, notification)
        except Exception as exc:  # a channel bug must not stop the others
            logger.error(
                "notification channel crashed", extra={"channel": name, "error": type(exc).__name__}
            )
            return DeliveryResult(name, DeliveryStatus.FAILED, f"unexpected {type(exc).__name__}")

    async def send_test(self, user: User, channels: list[str]) -> list[DeliveryResult]:
        n = Notification(
            title="Test notification",
            body="This is a test from Stock Market Intelligence. If you can read this, the channel works.",
            payload={"trigger": "test", "is_estimate": False},
        )  # fmt: skip
        return [await self._send(c, self.recipient(user), n) for c in dict.fromkeys(channels)]

    # --- public market updates ---------------------------------------------------------
    async def _broadcast_news(self, facts: list[ArticleFacts]) -> int:
        """Tell connected clients about newly analysed, high-impact articles (estimates, labelled)."""
        floor = LEVEL_RANK[ImpactLevel(self.settings.ws_broadcast_min_level)]
        sent = 0
        for f in sorted(facts, key=lambda f: f.published_at):
            if (
                f.id in self._broadcast_seen
                or f.analyzed_at is None
                or f.analyzed_at < self._started_at
            ):
                continue
            level = f.top_level
            if level is None or LEVEL_RANK[level] < floor:
                continue
            self._broadcast_seen[f.id] = f.published_at
            if not await self.hub.claim_news(
                f.id, self.settings.alert_max_article_age_hours * 3600
            ):
                continue
            tickers = sorted({f.tickers[a.company_id] for a in f.assessments
                              if a.company_id in f.tickers and a.relation == "direct"})  # fmt: skip
            sectors = sorted(set(f.sector_names.values()))
            await self.hub.broadcast(
                {
                    "type": "news", "article_id": f.id, "headline": f.title, "url": f.url, "source": f.source_name,
                    "published_at": to_utc_iso(f.published_at),
                    "event_type": f.primary_event.value if f.primary_event else None,
                    "impact_level": level.value, "tone": f.tone, "tickers": tickers, "sectors": sectors,
                    "is_estimate": True, "is_sample": f.is_sample, "note": "Impact is a model estimate, not a forecast.",
                }
            )  # fmt: skip
            sent += 1
        return sent

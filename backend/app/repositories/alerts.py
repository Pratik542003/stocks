from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, noload

from app.core.timeutils import utc_now
from app.models.analysis import (
    EventClassification,
    ModelVersion,
    SentimentResult,
    StockImpactAssessment,
)
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.enums import DeliveryStatus
from app.models.market import Company, Sector
from app.models.news import NewsArticle, NewsSource
from app.models.user import Alert, AlertDelivery, AlertEvent, User, Watchlist, WatchlistItem
from app.services.impact.engine import LEVEL_RANK
from app.services.notifications.types import ArticleFacts, AssessmentFact, Scope
from app.services.sentiment.aggregate import Row

FACTS_LIMIT = 1000


class AlertRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- rules -------------------------------------------------------------------------
    async def count_for_user(self, user_id: int) -> int:
        stmt = select(func.count()).select_from(Alert).where(Alert.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one()

    async def list_for_user(self, user_id: int) -> Sequence[Alert]:
        stmt = select(Alert).where(Alert.user_id == user_id).order_by(Alert.id)
        return (await self.session.scalars(stmt)).all()

    async def get_for_user(self, alert_id: int, user_id: int) -> Alert | None:
        stmt = select(Alert).where(Alert.id == alert_id, Alert.user_id == user_id)
        return (await self.session.scalars(stmt)).first()

    async def active_rules(self) -> Sequence[tuple[Alert, User]]:
        stmt = (
            select(Alert, User)
            .join(User, User.id == Alert.user_id)
            .where(Alert.is_active.is_(True), User.is_active.is_(True))
            .order_by(Alert.id)
            .with_for_update(of=Alert)
            .execution_options(populate_existing=True)
        )
        return [(a, u) for a, u in (await self.session.execute(stmt)).all()]

    async def scopes(self, watchlist_ids: Sequence[int]) -> dict[int, Scope]:
        if not watchlist_ids:
            return {}
        stmt = select(
            WatchlistItem.watchlist_id, WatchlistItem.company_id, WatchlistItem.sector_id
        ).where(WatchlistItem.watchlist_id.in_(list(watchlist_ids)))
        companies: dict[int, set[int]] = {w: set() for w in watchlist_ids}
        sectors: dict[int, set[int]] = {w: set() for w in watchlist_ids}
        for wid, cid, sid in (await self.session.execute(stmt)).all():
            if cid is not None:
                companies[wid].add(cid)
            if sid is not None:
                sectors[wid].add(sid)
        return {w: Scope(frozenset(companies[w]), frozenset(sectors[w])) for w in watchlist_ids}

    async def company_names(self, ids: Sequence[int]) -> dict[int, str]:
        if not ids:
            return {}
        rows = await self.session.execute(
            select(Company.id, Company.ticker).where(Company.id.in_(list(ids)))
        )
        return dict(rows.all())

    async def sector_names(self, ids: Sequence[int]) -> dict[int, str]:
        if not ids:
            return {}
        rows = await self.session.execute(
            select(Sector.id, Sector.name).where(Sector.id.in_(list(ids)))
        )
        return dict(rows.all())

    # --- events ------------------------------------------------------------------------
    async def pending_deliveries(self, stale_before: datetime) -> Sequence[int]:
        # A worker may have stopped after provider acceptance. Retrying those blindly
        # risks a second send. Only unclaimed jobs are safe to resume automatically.
        await self.session.execute(
            update(AlertDelivery)
            .where(
                AlertDelivery.status == DeliveryStatus.SENDING,
                AlertDelivery.updated_at < stale_before,
            )
            .values(status=DeliveryStatus.FAILED, detail="Delivery interrupted, outcome unknown")
        )
        return (
            await self.session.scalars(
                select(AlertDelivery.id)
                .where(AlertDelivery.status == DeliveryStatus.PENDING)
                .order_by(AlertDelivery.id)
            )
        ).all()

    async def claim_delivery(self, delivery_id: int) -> tuple[str, AlertEvent, Alert, User] | None:
        result = await self.session.execute(
            update(AlertDelivery)
            .where(AlertDelivery.id == delivery_id, AlertDelivery.status == DeliveryStatus.PENDING)
            .values(status=DeliveryStatus.SENDING)
        )
        if not result.rowcount:
            return None
        stmt = (
            select(AlertDelivery.channel, AlertEvent, Alert, User)
            .join_from(AlertDelivery, AlertEvent, AlertEvent.id == AlertDelivery.event_id)
            .join(Alert, Alert.id == AlertEvent.alert_id)
            .join(User, User.id == Alert.user_id)
            .where(AlertDelivery.id == delivery_id, AlertEvent.user_id == User.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).tuples().one_or_none()

    async def finish_delivery(
        self, delivery_id: int, status: DeliveryStatus, attempts: int, detail: str | None
    ) -> None:
        await self.session.execute(
            update(AlertDelivery)
            .where(AlertDelivery.id == delivery_id, AlertDelivery.status == DeliveryStatus.SENDING)
            .values(status=status, detail=detail, attempts=attempts)
        )

    async def existing_keys(
        self, alert_ids: Sequence[int], since: datetime
    ) -> set[tuple[int, str]]:
        if not alert_ids:
            return set()
        stmt = select(AlertEvent.alert_id, AlertEvent.dedupe_key).where(
            AlertEvent.alert_id.in_(list(alert_ids)), AlertEvent.created_at >= since
        )
        return {(a, k) for a, k in (await self.session.execute(stmt)).all()}

    async def list_events(
        self, user_id: int, *, offset: int, limit: int, unread_only: bool, trigger: str | None
    ) -> tuple[Sequence[AlertEvent], int]:
        stmt = select(AlertEvent).where(AlertEvent.user_id == user_id)
        if unread_only:
            stmt = stmt.where(AlertEvent.read_at.is_(None))
        if trigger:
            stmt = stmt.where(AlertEvent.trigger_type == trigger)
        total = (
            await self.session.execute(select(func.count()).select_from(stmt.subquery()))
        ).scalar_one()
        rows = (
            (
                await self.session.scalars(
                    stmt.options(joinedload(AlertEvent.alert))
                    .order_by(AlertEvent.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            )
            .unique()
            .all()
        )
        return rows, total

    async def get_event(self, event_id: int, user_id: int) -> AlertEvent | None:
        stmt = select(AlertEvent).where(AlertEvent.id == event_id, AlertEvent.user_id == user_id)
        return (await self.session.scalars(stmt)).first()

    async def mark_all_read(self, user_id: int) -> int:
        res = await self.session.execute(
            update(AlertEvent)
            .where(AlertEvent.user_id == user_id, AlertEvent.read_at.is_(None))
            .values(read_at=utc_now())
        )
        return res.rowcount or 0

    async def unread_count(self, user_id: int) -> int:
        stmt = (
            select(func.count())
            .select_from(AlertEvent)
            .where(AlertEvent.user_id == user_id, AlertEvent.read_at.is_(None))
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def recent_unread(self, user_id: int, limit: int = 5) -> Sequence[AlertEvent]:
        stmt = (
            select(AlertEvent)
            .where(AlertEvent.user_id == user_id, AlertEvent.read_at.is_(None))
            .order_by(AlertEvent.id.desc())
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

    # --- article facts -----------------------------------------------------------------
    async def recent_facts(
        self,
        since: datetime,
        *,
        until: datetime,
        include_sample: bool,
        limit: int | None = None,
    ) -> list[ArticleFacts]:
        """Analysed, non-duplicate articles published since `since`, with everything rules need."""
        stmt = (
            select(NewsArticle, NewsSource.slug, NewsSource.name)
            .join(NewsSource, NewsSource.id == NewsArticle.source_id)
            .where(NewsArticle.published_at.between(since, until), NewsArticle.duplicate_of_id.is_(None),
                   NewsArticle.impact_analyzed_at <= until)
            .order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
            .limit(limit)
        )  # fmt: skip
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        facts: dict[int, ArticleFacts] = {}
        for article, slug, name in (await self.session.execute(stmt)).all():
            facts[article.id] = ArticleFacts(
                id=article.id, title=article.title, url=article.url, source_slug=slug, source_name=name,
                published_at=article.published_at, analyzed_at=article.impact_analyzed_at, is_sample=article.is_sample,
            )  # fmt: skip
        ids = list(facts)
        for start in range(0, len(ids), FACTS_LIMIT):
            await self._load_analysis(facts, ids[start : start + FACTS_LIMIT])
        return list(facts.values())

    async def _load_analysis(self, facts: dict[int, ArticleFacts], ids: list[int]) -> None:
        for aid, cid, rel, ticker, sector_id in (
            await self.session.execute(
                select(ArticleCompanyMention.article_id, ArticleCompanyMention.company_id,
                       ArticleCompanyMention.relevance_score, Company.ticker, Company.sector_id)
                .join(Company, Company.id == ArticleCompanyMention.company_id)
                .where(ArticleCompanyMention.article_id.in_(ids))
            )
        ).all():  # fmt: skip
            facts[aid].companies[cid] = rel
            facts[aid].tickers[cid] = ticker
            if sector_id is not None:
                facts[aid].company_sectors[cid] = sector_id
        for aid, sid, score, sname in (
            await self.session.execute(
                select(ArticleSectorTag.article_id, ArticleSectorTag.sector_id, ArticleSectorTag.score, Sector.name)
                .join(Sector, Sector.id == ArticleSectorTag.sector_id)
                .where(ArticleSectorTag.article_id.in_(ids))
            )
        ).all():  # fmt: skip
            facts[aid].sectors[sid] = score
            facts[aid].sector_names[sid] = sname
        for a in (
            await self.session.scalars(
                select(StockImpactAssessment).where(StockImpactAssessment.article_id.in_(ids))
            )
        ).all():
            facts[a.article_id].assessments.append(
                AssessmentFact(a.company_id, a.sector_id, a.impact_level, LEVEL_RANK[a.impact_level],
                               a.direction.value, a.relation)
            )  # fmt: skip
            if (
                a.sector_id is not None
                and a.sector
                and a.sector_id not in facts[a.article_id].sector_names
            ):
                facts[a.article_id].sector_names[a.sector_id] = a.sector.name
            if (
                a.company_id is not None
                and a.company
                and a.company_id not in facts[a.article_id].tickers
            ):
                facts[a.article_id].tickers[a.company_id] = a.company.ticker
        for aid, etype in (
            await self.session.execute(
                select(EventClassification.article_id, EventClassification.event_type)
                .where(EventClassification.article_id.in_(ids), EventClassification.is_primary.is_(True))
            )
        ).all():  # fmt: skip
            facts[aid].primary_event = etype
        for aid, label, score in (
            await self.session.execute(
                select(SentimentResult.article_id, SentimentResult.label, SentimentResult.sentiment_score)
                .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
                .where(SentimentResult.article_id.in_(ids), ModelVersion.is_active.is_(True),
                       ModelVersion.task == "sentiment")
            )
        ).all():  # fmt: skip
            facts[aid].tone = label.value
            facts[aid].sentiment_score = score


class WatchlistRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def companies_by_ticker(self, tickers: Sequence[str]) -> dict[str, Company]:
        if not tickers:
            return {}
        stmt = (
            select(Company)
            .where(Company.is_active.is_(True), Company.ticker.in_(tickers))
            .options(joinedload(Company.sector), noload(Company.aliases))
        )
        return {company.ticker: company for company in await self.session.scalars(stmt)}

    async def sentiment_rows(
        self,
        scope: Scope,
        since: datetime,
        until: datetime,
        *,
        min_company: float,
        min_sector: float,
        include_sample: bool,
    ) -> dict[tuple[str, int], list[Row]]:
        """Load all watched subjects with at most two queries, using the active model only."""
        out: dict[tuple[str, int], list[Row]] = {}
        for kind, ids, table, target, weight, floor in (
            (
                "company",
                scope.company_ids,
                ArticleCompanyMention,
                ArticleCompanyMention.company_id,
                ArticleCompanyMention.relevance_score,
                min_company,
            ),
            (
                "sector",
                scope.sector_ids,
                ArticleSectorTag,
                ArticleSectorTag.sector_id,
                ArticleSectorTag.score,
                min_sector,
            ),
        ):
            if not ids:
                continue
            stmt = (
                select(
                    target,
                    NewsArticle.published_at,
                    weight,
                    SentimentResult.label,
                    SentimentResult.confidence,
                    SentimentResult.sentiment_score,
                )
                .select_from(table)
                .join(NewsArticle, NewsArticle.id == table.article_id)
                .join(SentimentResult, SentimentResult.article_id == NewsArticle.id)
                .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
                .where(
                    target.in_(ids),
                    weight >= floor,
                    NewsArticle.published_at.between(since, until),
                    NewsArticle.duplicate_of_id.is_(None),
                    ModelVersion.is_active.is_(True),
                    ModelVersion.task == "sentiment",
                )
            )
            if not include_sample:
                stmt = stmt.where(NewsArticle.is_sample.is_(False))
            for (
                subject_id,
                published,
                relevance,
                label,
                confidence,
                score,
            ) in await self.session.execute(stmt):
                out.setdefault((kind, subject_id), []).append(
                    (published, relevance, label, confidence, score)
                )
        return out

    async def count_for_user(self, user_id: int) -> int:
        stmt = select(func.count()).select_from(Watchlist).where(Watchlist.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one()

    async def list_for_user(self, user_id: int) -> Sequence[Watchlist]:
        stmt = (
            select(Watchlist)
            .where(Watchlist.user_id == user_id)
            .options(joinedload(Watchlist.items).joinedload(WatchlistItem.company),
                     joinedload(Watchlist.items).joinedload(WatchlistItem.sector))
            .order_by(Watchlist.id)
        )  # fmt: skip
        return (await self.session.scalars(stmt)).unique().all()

    async def get_for_user(self, watchlist_id: int, user_id: int) -> Watchlist | None:
        stmt = (
            select(Watchlist)
            .where(Watchlist.id == watchlist_id, Watchlist.user_id == user_id)
            .options(joinedload(Watchlist.items).joinedload(WatchlistItem.company),
                     joinedload(Watchlist.items).joinedload(WatchlistItem.sector))
        )  # fmt: skip
        return (await self.session.scalars(stmt)).unique().first()

    async def by_name(self, user_id: int, name: str) -> Watchlist | None:
        stmt = select(Watchlist).where(
            Watchlist.user_id == user_id, func.lower(Watchlist.name) == name.lower()
        )
        return (await self.session.scalars(stmt)).first()

    async def articles_for_scope(
        self, company_ids: Sequence[int], sector_ids: Sequence[int], *,
        min_relevance: float, min_sector_score: float, offset: int, limit: int, include_sample: bool = True,
    ) -> tuple[list[NewsArticle], int]:  # fmt: skip
        """Articles mentioning a watched stock or tagged with a watched sector, newest first."""
        conditions = []
        if company_ids:
            conditions.append(
                select(ArticleCompanyMention.id)
                .where(ArticleCompanyMention.article_id == NewsArticle.id,
                       ArticleCompanyMention.company_id.in_(list(company_ids)),
                       ArticleCompanyMention.relevance_score >= min_relevance)
                .exists()
            )  # fmt: skip
        if sector_ids:
            conditions.append(
                select(ArticleSectorTag.id)
                .where(ArticleSectorTag.article_id == NewsArticle.id,
                       ArticleSectorTag.sector_id.in_(list(sector_ids)),
                       ArticleSectorTag.score >= min_sector_score)
                .exists()
            )  # fmt: skip
        if not conditions:
            return [], 0
        stmt = (
            select(NewsArticle)
            .options(joinedload(NewsArticle.source))
            .where(
                NewsArticle.duplicate_of_id.is_(None),
                NewsArticle.published_at <= utc_now(),
                or_(*conditions),
            )
        )
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        total = (
            await self.session.execute(select(func.count()).select_from(stmt.subquery()))
        ).scalar_one()
        rows = (
            (
                await self.session.scalars(
                    stmt.order_by(NewsArticle.published_at.desc(), NewsArticle.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            )
            .unique()
            .all()
        )
        return list(rows), total

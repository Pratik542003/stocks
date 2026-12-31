from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutils import utc_now
from app.models.analysis import ModelVersion, SentimentResult, StockImpactAssessment
from app.models.backtest import BacktestResult, BacktestRun
from app.models.enums import BacktestStatus, SentimentLabel
from app.models.market import Company, Sector
from app.models.news import NewsArticle


@dataclass(slots=True)
class AssessmentRow:
    assessment_id: int
    article_id: int
    target: str  # ticker (stock target) or sector slug (sector target)
    company_id: int | None
    sector_id: int | None
    direction: str
    level: str
    relation: str
    event_type: str | None
    published_at: datetime
    precision: str | None
    headline: str
    tone: SentimentLabel | None


class BacktestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def assessments(
        self,
        *,
        target: str,
        since: datetime | None,
        until: datetime | None,
        include_sample: bool,
        relation: str | None,
        event_types: Sequence[str] | None,
    ) -> list[AssessmentRow]:
        """Stored impact estimates joined with what is known about the article. Duplicate
        (follow-on) coverage is excluded so one story is not counted many times."""
        tone = (
            select(SentimentResult.article_id.label("article_id"), SentimentResult.label.label("label"))
            .join(ModelVersion, ModelVersion.id == SentimentResult.model_version_id)
            .where(ModelVersion.is_active.is_(True), ModelVersion.task == "sentiment")
            .subquery()
        )
        A = StockImpactAssessment
        stmt = (
            select(A, NewsArticle.published_at, NewsArticle.raw_metadata, NewsArticle.title,
                   tone.c.label, Company.ticker, Sector.slug)
            .join(NewsArticle, NewsArticle.id == A.article_id)
            .outerjoin(tone, tone.c.article_id == A.article_id)
            .outerjoin(Company, Company.id == A.company_id)
            .outerjoin(Sector, Sector.id == A.sector_id)
            .where(NewsArticle.duplicate_of_id.is_(None))
            .order_by(NewsArticle.published_at, A.id)
        )  # fmt: skip
        stmt = stmt.where(A.company_id.is_not(None) if target == "stock" else A.company_id.is_(None))
        if target == "sector":
            stmt = stmt.where(A.sector_id.is_not(None))
        if since is not None:
            stmt = stmt.where(NewsArticle.published_at >= since)
        if until is not None:
            stmt = stmt.where(NewsArticle.published_at <= until)
        if not include_sample:
            stmt = stmt.where(NewsArticle.is_sample.is_(False))
        if relation:
            stmt = stmt.where(A.relation == relation)
        if event_types:
            stmt = stmt.where(A.event_type.in_(list(event_types)))
        rows: list[AssessmentRow] = []
        for a, published, meta, title, label, ticker, slug in (await self.session.execute(stmt)).all():
            key = ticker if target == "stock" else slug
            if key is None:
                continue
            rows.append(
                AssessmentRow(
                    assessment_id=a.id, article_id=a.article_id, target=key, company_id=a.company_id,
                    sector_id=a.sector_id, direction=a.direction.value, level=a.impact_level.value,
                    relation=a.relation, event_type=a.event_type.value if a.event_type else None,
                    published_at=published, precision=(meta or {}).get("published_at_precision"),
                    headline=title, tone=label,
                )
            )  # fmt: skip
        return rows

    # --- runs --------------------------------------------------------------------------
    async def create_run(self, run_id: str, params: dict, user_id: int | None) -> BacktestRun:  # type: ignore[type-arg]
        run = BacktestRun(id=run_id, params=params, summary={}, requested_by_id=user_id)
        self.session.add(run)
        await self.session.flush()
        return run

    async def get_run(self, run_id: str) -> BacktestRun | None:
        return await self.session.get(BacktestRun, run_id)

    async def latest_run(self, *, completed_only: bool = True) -> BacktestRun | None:
        stmt = select(BacktestRun).order_by(BacktestRun.created_at.desc(), BacktestRun.id)
        if completed_only:
            stmt = stmt.where(BacktestRun.status == BacktestStatus.COMPLETED)
        return (await self.session.scalars(stmt.limit(1))).first()

    async def list_runs(self, limit: int = 20) -> Sequence[BacktestRun]:
        stmt = select(BacktestRun).order_by(BacktestRun.created_at.desc()).limit(limit)
        return (await self.session.scalars(stmt)).all()

    async def results(
        self, run_id: str, *, horizon: str | None = None, group_type: str | None = None
    ) -> Sequence[BacktestResult]:
        stmt = select(BacktestResult).where(BacktestResult.run_id == run_id).order_by(BacktestResult.id)
        if horizon:
            stmt = stmt.where(BacktestResult.horizon == horizon)
        if group_type:
            stmt = stmt.where(BacktestResult.group_type == group_type)
        return (await self.session.scalars(stmt)).all()

    async def fail_interrupted(self) -> int:
        """Runs still marked pending/running at startup were cut off by a restart."""
        res = await self.session.execute(
            update(BacktestRun)
            .where(BacktestRun.status.in_([BacktestStatus.PENDING, BacktestStatus.RUNNING]))
            .values(status=BacktestStatus.FAILED, error_message="Interrupted by a server restart",
                    completed_at=utc_now())
        )  # fmt: skip
        return res.rowcount or 0

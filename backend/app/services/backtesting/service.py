import asyncio
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.timeutils import utc_now
from app.database.session import session_scope
from app.models.backtest import BacktestResult, BacktestRun
from app.models.enums import BacktestStatus
from app.repositories.backtest import BacktestRepository
from app.services.backtesting.engine import BacktestConfig, BacktestEngine, BacktestError
from app.services.market_data.service import MarketDataService

logger = logging.getLogger(__name__)


class BacktestService:
    """Creates, runs and tracks backtests. Runs execute one at a time, in the background by default."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        market: MarketDataService,
        engine: BacktestEngine | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.market = market
        self.engine = engine or BacktestEngine(market.calendar)
        self._lock = asyncio.Semaphore(1)
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(
        self, session: AsyncSession, cfg: BacktestConfig, *, user_id: int | None, wait: bool = False
    ) -> BacktestRun:
        run_id = str(uuid.uuid4())
        run = await BacktestRepository(session).create_run(run_id, cfg.to_params(), user_id)
        await session.commit()  # the background task opens its own session and must see the row
        if wait:
            await self.execute(run_id, cfg, user_id)
            await session.refresh(run)
        else:
            task = asyncio.create_task(self.execute(run_id, cfg, user_id))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return run

    async def execute(self, run_id: str, cfg: BacktestConfig, user_id: int | None) -> None:
        async with self._lock:
            try:
                async for session in session_scope(self.session_factory):
                    run = await BacktestRepository(session).get_run(run_id)
                    if run is None:
                        return
                    run.status, run.started_at = BacktestStatus.RUNNING, utc_now()
                    await session.commit()
                    try:
                        out = await self.engine.run(
                            session, cfg, provider=self.market.provider.name,
                            provider_is_synthetic=self.market.provider.is_synthetic,
                        )  # fmt: skip
                    except BacktestError as exc:
                        run.status, run.error_message = BacktestStatus.FAILED, str(exc)
                    else:
                        for r in out.rows:
                            session.add(
                                BacktestResult(
                                    run_id=run_id, requested_by_id=user_id, status=BacktestStatus.COMPLETED,
                                    started_at=run.started_at, completed_at=utc_now(), **r,
                                )
                            )
                        run.summary, run.status = out.summary, BacktestStatus.COMPLETED
                    run.completed_at = utc_now()
            except Exception as exc:
                logger.exception("backtest failed", extra={"run_id": run_id})
                await self._mark_failed(run_id, f"Unexpected error ({type(exc).__name__}); see server logs")

    async def _mark_failed(self, run_id: str, message: str) -> None:
        try:
            async for session in session_scope(self.session_factory):
                run = await BacktestRepository(session).get_run(run_id)
                if run is not None:
                    run.status, run.error_message, run.completed_at = BacktestStatus.FAILED, message, utc_now()
        except Exception:
            logger.exception("could not record backtest failure", extra={"run_id": run_id})

    async def recover_interrupted(self) -> int:
        count = 0
        async for session in session_scope(self.session_factory):
            count = await BacktestRepository(session).fail_interrupted()
        return count

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

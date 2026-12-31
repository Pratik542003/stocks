from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from app.api.deps import CurrentSuperuser, DbSession
from app.core.exceptions import NotFoundError
from app.models.backtest import BacktestResult, BacktestRun
from app.repositories.backtest import BacktestRepository
from app.schemas.backtest import (
    BacktestResultRead,
    BacktestResults,
    BacktestRunRead,
    BacktestRunRequest,
)
from app.schemas.common import ErrorResponse
from app.services.backtesting.engine import BacktestConfig

router = APIRouter(prefix="/backtest", tags=["Backtest"])

NOTES = [
    "A backtest measures how prices moved after news; it cannot show that the news caused the move.",
    "Abnormal return = stock return minus benchmark return over the identical window.",
    "Accuracy, its 95% interval and p-value count each NEWS DAY once (stocks reacting to the same story "
    "or the same market day are not independent). Results marked `insufficient` rest on fewer news days "
    "than `min_sample`.",
    "Impact rules were written by hand and tuned on small hand-made sets, not on these prices; if you "
    "tune rules on a backtest, re-test on news published after the tuning.",
]


def _run(r: BacktestRun) -> BacktestRunRead:
    return BacktestRunRead(
        id=r.id, status=r.status, params=r.params, summary=r.summary, error_message=r.error_message,
        created_at=r.created_at, started_at=r.started_at, completed_at=r.completed_at, disclaimer=r.disclaimer,
    )  # fmt: skip


def _result(r: BacktestResult) -> BacktestResultRead:
    return BacktestResultRead(
        horizon=r.horizon, group_type=r.group_type, group_value=r.group_value,  # type: ignore[arg-type]
        sample_size=r.sample_size, avg_return=r.avg_return, avg_benchmark_return=r.avg_benchmark_return,
        avg_abnormal_return=r.avg_abnormal_return, directional_accuracy=r.directional_accuracy,
        false_positive_rate=r.false_positive_rate, metrics=r.metrics,
    )  # fmt: skip


@router.post(
    "/run",
    response_model=BacktestRunRead,
    status_code=202,
    summary="Validate stored impact estimates against what prices did (superuser)",
    description="Starts a backtest in the background (`wait=true` runs it inline). Poll "
    "`GET /backtest/results?run_id=...`. Requires stored estimates (Phase 5) and prices (Phase 6, "
    "`POST /market/refresh`). Look-ahead is prevented by entering at the first price observable after "
    "publication, using final bars only and judging 'meaningful' moves with pre-news volatility.",
    responses={403: {"model": ErrorResponse}},
)
async def run_backtest(
    body: BacktestRunRequest, request: Request, response: Response, session: DbSession, user: CurrentSuperuser
) -> BacktestRunRead:
    cfg = BacktestConfig(
        horizons=tuple(body.horizons), benchmark=body.benchmark, target=body.target, relation=body.relation,
        event_types=tuple(e.value for e in body.event_types) if body.event_types else None,
        since=body.since, until=body.until, include_sample=body.include_sample,
        allow_synthetic=body.allow_synthetic, latency_minutes=body.latency_minutes,
        reaction_base=body.reaction_base, sigma_multiple=body.sigma_multiple,
        flag_min_level=body.flag_min_level.value, min_sample=body.min_sample,
    )  # fmt: skip
    run = await request.app.state.backtest_service.start(session, cfg, user_id=user.id, wait=body.wait)
    if body.wait:
        response.status_code = 200
    return _run(run)


@router.get(
    "/results",
    response_model=BacktestResults,
    summary="Aggregated results of a backtest run (latest completed run by default)",
    description="Rows are grouped by `group_type`: `overall`, `event_type`, `sentiment` (accuracy of news "
    "tone), `direction`, `impact_level`, `relation` and `entry_basis`, for each horizon. Returns are in "
    "percent. Observed price reactions, not predictions.",
)
async def backtest_results(
    session: DbSession,
    run_id: Annotated[str | None, Query(description="Defaults to the latest completed run")] = None,
    horizon: str | None = None,
    group_type: str | None = None,
) -> BacktestResults:
    repo = BacktestRepository(session)
    run = await repo.get_run(run_id) if run_id else await repo.latest_run()
    if run_id and run is None:
        raise NotFoundError(f"Backtest run '{run_id}' not found")
    if run is None:
        return BacktestResults(run=None, results=[], notes=["No backtest has completed yet. Start one with POST /backtest/run."] + NOTES)
    rows = await repo.results(run.id, horizon=horizon, group_type=group_type)
    return BacktestResults(run=_run(run), results=[_result(r) for r in rows], notes=NOTES)


@router.get("/runs", response_model=list[BacktestRunRead], summary="Recent backtest runs")
async def list_runs(session: DbSession, limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[BacktestRunRead]:
    return [_run(r) for r in await BacktestRepository(session).list_runs(limit)]

import asyncio
import time

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app import __version__
from app.api.deps import SettingsDep
from app.core.constants import DISPLAY_TIMEZONE
from app.core.timeutils import to_ist, utc_now
from app.schemas.health import ComponentHealth, HealthResponse

router = APIRouter(tags=["Health"])


async def _check_database(request: Request, timeout: float) -> ComponentHealth:
    start = time.perf_counter()
    try:
        # Own session (no commit/teardown coupling) so a broken DB cannot break this endpoint.
        async with request.app.state.session_factory() as session:
            await asyncio.wait_for(session.execute(text("SELECT 1")), timeout)
    except Exception as exc:  # any failure means the DB is unusable for requests
        return ComponentHealth(status="down", detail=type(exc).__name__)
    return ComponentHealth(status="ok", latency_ms=round((time.perf_counter() - start) * 1000, 2))


async def _check_redis(request: Request, timeout: float) -> ComponentHealth:
    redis = request.app.state.redis
    if redis is None:
        return ComponentHealth(status="disabled", detail="Redis not configured or unreachable at startup")
    start = time.perf_counter()
    try:
        await asyncio.wait_for(redis.ping(), timeout)
    except Exception as exc:
        return ComponentHealth(status="degraded", detail=type(exc).__name__)
    return ComponentHealth(status="ok", latency_ms=round((time.perf_counter() - start) * 1000, 2))


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health",
    responses={503: {"model": HealthResponse, "description": "Database unavailable"}},
)
async def health(request: Request, response: Response, settings: SettingsDep) -> HealthResponse:
    timeout = settings.health_check_timeout_seconds
    database, redis = await _check_database(request, timeout), await _check_redis(request, timeout)

    if database.status == "down":
        overall = "unhealthy"
        response.status_code = 503
    elif redis.status == "degraded":
        overall = "degraded"
    else:
        overall = "ok"

    now = utc_now()
    return HealthResponse(
        status=overall,
        version=__version__,
        environment=settings.app_env,
        timestamp_utc=now,
        timestamp_ist=to_ist(now).isoformat(),
        display_timezone=DISPLAY_TIMEZONE,
        components={"database": database, "redis": redis},
    )

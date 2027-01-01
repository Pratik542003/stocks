from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from app.api.deps import CurrentSuperuser, CurrentUser, DbSession, Pagination
from app.core.exceptions import AppError, NotFoundError
from app.core.timeutils import utc_now
from app.models.enums import AlertChannel, AlertTrigger
from app.models.user import Alert, AlertEvent
from app.repositories.alerts import AlertRepository, WatchlistRepository
from app.schemas.alerts import (
    AlertCreate,
    AlertEventRead,
    AlertRead,
    AlertRunResult,
    AlertUpdate,
    DeliveryRead,
    ReadAllResult,
    TestNotificationRequest,
    TestNotificationResult,
)
from app.schemas.common import ErrorResponse, Page

router = APIRouter(prefix="/alerts", tags=["Alerts"])
_ERR = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}


def _alert(a: Alert) -> AlertRead:
    return AlertRead.model_validate(a)


def _event(e: AlertEvent) -> AlertEventRead:
    return AlertEventRead(
        id=e.id, alert_id=e.alert_id, alert_name=e.alert.name, trigger_type=e.trigger_type, title=e.title,
        message=e.message, severity=e.severity, article_id=e.article_id, payload=e.payload,
        created_at=e.created_at, read_at=e.read_at, suppressed=bool(e.payload.get("suppressed")),
        deliveries=[DeliveryRead(channel=d.channel, status=d.status, detail=d.detail, attempts=d.attempts)
                    for d in sorted(e.deliveries, key=lambda d: d.id)],
    )  # fmt: skip


def _check_channels(channels: list[AlertChannel], telegram_chat_id: str | None) -> None:
    if AlertChannel.TELEGRAM in channels and not telegram_chat_id:
        raise AppError(
            422, "telegram_not_linked",
            "Save your Telegram chat id with PATCH /auth/me, then check delivery with POST /alerts/test",
        )  # fmt: skip


@router.post(
    "",
    response_model=AlertRead,
    status_code=201,
    summary="Create an alert rule",
    description="A rule says *when* to notify (`trigger_type` plus thresholds) and *where* (`channels`). Only "
    "news published after the rule is created can fire it, and the same news never notifies a rule twice. "
    "Alert impact levels are model estimates, not forecasts.",
    responses={**_ERR, 422: {"model": ErrorResponse}},
)
async def create_alert(
    body: AlertCreate, request: Request, session: DbSession, user: CurrentUser
) -> AlertRead:
    settings = request.app.state.settings
    repo = AlertRepository(session)
    if await repo.count_for_user(user.id) >= settings.max_alerts_per_user:
        raise AppError(
            422, "too_many_alerts", f"At most {settings.max_alerts_per_user} alert rules per user"
        )
    if (
        body.watchlist_id is not None
        and await WatchlistRepository(session).get_for_user(body.watchlist_id, user.id) is None
    ):
        raise NotFoundError("Watchlist not found")
    _check_channels(body.channels, user.telegram_chat_id)
    alert = Alert(
        user_id=user.id, watchlist_id=body.watchlist_id, name=body.name, trigger_type=body.trigger_type,
        channels=[c.value for c in dict.fromkeys(body.channels)], min_impact_level=body.min_impact_level,
        min_abs_sentiment_score=body.min_abs_sentiment_score,
        sentiment_change_threshold=body.sentiment_change_threshold, cooldown_minutes=body.cooldown_minutes,
        is_active=body.is_active, notes=body.notes,
    )  # fmt: skip
    session.add(alert)
    await session.flush()
    return _alert(alert)


@router.get("", response_model=list[AlertRead], summary="Your alert rules", responses=_ERR)
async def list_alerts(session: DbSession, user: CurrentUser) -> list[AlertRead]:
    return [_alert(a) for a in await AlertRepository(session).list_for_user(user.id)]


@router.get(
    "/events",
    response_model=Page[AlertEventRead],
    summary="Notifications your rules have produced, newest first",
    description="History of fired alerts with per-channel delivery status (`pending`, `sending`, `sent`, `failed`, `skipped` plus "
    "the reason). Delivery over WebSocket only reaches clients that are connected at that moment, so this "
    "list is the reliable record.",
    responses=_ERR,
)
async def list_events(
    session: DbSession,
    user: CurrentUser,
    pagination: Pagination,
    unread_only: bool = False,
    trigger_type: Annotated[AlertTrigger | None, Query()] = None,
) -> Page[AlertEventRead]:
    rows, total = await AlertRepository(session).list_events(
        user.id, offset=pagination.offset, limit=pagination.page_size, unread_only=unread_only,
        trigger=trigger_type.value if trigger_type else None,
    )  # fmt: skip
    return Page.build([_event(e) for e in rows], total, pagination)


@router.post(
    "/events/read-all",
    response_model=ReadAllResult,
    summary="Mark all notifications as read",
    responses=_ERR,
)
async def read_all(session: DbSession, user: CurrentUser) -> ReadAllResult:
    return ReadAllResult(marked_read=await AlertRepository(session).mark_all_read(user.id))


@router.post(
    "/events/{event_id}/read",
    response_model=AlertEventRead,
    summary="Mark one notification as read",
    responses=_ERR,
)
async def read_event(event_id: int, session: DbSession, user: CurrentUser) -> AlertEventRead:
    event = await AlertRepository(session).get_event(event_id, user.id)
    if event is None:
        raise NotFoundError("Notification not found")
    event.read_at = event.read_at or utc_now()
    await session.flush()
    await session.refresh(event, ["alert", "deliveries"])
    return _event(event)


@router.post(
    "/test",
    response_model=TestNotificationResult,
    summary="Send yourself a test notification on the chosen channels",
    description="Use it to check delivery to your Telegram chat or account email. A channel that is not "
    "configured reports `skipped` with the reason instead of failing.",
    responses=_ERR,
)
async def test_notification(
    body: TestNotificationRequest, request: Request, user: CurrentUser
) -> TestNotificationResult:
    limiter = request.app.state.notification_limiter
    if limiter is not None:
        quota = await limiter.hit(f"notification-test:{user.id}")
        if not quota.allowed:
            raise AppError(
                429,
                "rate_limited",
                "Wait before sending another test notification",
                headers={"Retry-After": str(quota.retry_after)},
            )
    results = await request.app.state.alert_service.send_test(
        user, [c.value for c in body.channels]
    )
    return TestNotificationResult(
        results=[
            DeliveryRead(channel=r.channel, status=r.status, detail=r.detail, attempts=r.attempts)
            for r in results
        ]
    )


@router.post(
    "/evaluate",
    response_model=AlertRunResult,
    summary="Evaluate all alert rules now (superuser)",
    description="Normally this runs automatically after each news fetch when the scheduler is enabled.",
    responses={**_ERR, 403: {"model": ErrorResponse}},
)
async def evaluate_now(request: Request, session: DbSession, _: CurrentSuperuser) -> AlertRunResult:
    stats = await request.app.state.alert_service.analyze_pending(session)
    return AlertRunResult(
        rules=stats.rules, articles_considered=stats.articles_considered, events_created=stats.events_created,
        events_suppressed=stats.events_suppressed, deliveries=stats.deliveries, news_broadcast=stats.news_broadcast,
    )  # fmt: skip


@router.patch(
    "/{alert_id}", response_model=AlertRead, summary="Change or pause an alert rule", responses=_ERR
)
async def update_alert(
    alert_id: int, body: AlertUpdate, session: DbSession, user: CurrentUser
) -> AlertRead:
    alert = await AlertRepository(session).get_for_user(alert_id, user.id)
    if alert is None:
        raise NotFoundError("Alert not found")
    data = body.model_dump(exclude_unset=True)
    if data.get("channels") is not None:
        _check_channels(body.channels or [], user.telegram_chat_id)
        alert.channels = [c.value for c in dict.fromkeys(body.channels or [])]
    for key in ("name", "min_impact_level", "min_abs_sentiment_score", "sentiment_change_threshold",
                "cooldown_minutes", "is_active", "notes"):  # fmt: skip
        if key in data:
            if data[key] is None and key in {"name", "cooldown_minutes", "is_active"}:
                continue
            setattr(alert, key, getattr(body, key))
    if alert.trigger_type == AlertTrigger.SENTIMENT_CHANGE and alert.min_impact_level is not None:
        raise AppError(
            422, "invalid_threshold", "`min_impact_level` does not apply to `sentiment_change`"
        )
    if (
        alert.trigger_type != AlertTrigger.SENTIMENT_CHANGE
        and alert.sentiment_change_threshold is not None
    ):
        raise AppError(
            422,
            "invalid_threshold",
            "`sentiment_change_threshold` only applies to `sentiment_change`",
        )
    await session.flush()
    return _alert(alert)


@router.delete(
    "/{alert_id}", status_code=204, summary="Delete an alert rule and its history", responses=_ERR
)
async def delete_alert(alert_id: int, session: DbSession, user: CurrentUser) -> Response:
    alert = await AlertRepository(session).get_for_user(alert_id, user.id)
    if alert is None:
        raise NotFoundError("Alert not found")
    await session.delete(alert)
    return Response(status_code=204)

import asyncio
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import access_token_claims
from app.core.timeutils import to_utc_iso, utc_now
from app.repositories.alerts import AlertRepository
from app.repositories.users import UserRepository
from app.services.entity_detection.normalize import slugify
from app.services.notifications.hub import Connection

logger = logging.getLogger(__name__)
router = APIRouter()

HEARTBEAT_SECONDS = 30.0
MAX_MESSAGE_CHARS = 4096
MAX_FILTER_ITEMS = 100
MAX_AUTH_FAILURES = 5


def _origin_allowed(ws: WebSocket) -> bool:
    """Browsers send an Origin header; refuse pages from origins we do not serve (cross-site hijacking)."""
    settings = ws.app.state.settings
    origin = ws.headers.get("origin")
    if origin is None or settings.ws_allow_any_origin or "*" in settings.cors_origins:
        return True  # non-browser clients send no Origin
    return origin in settings.cors_origins


async def _authenticate(ws: WebSocket, conn: Connection, token: str) -> bool:
    settings = ws.app.state.settings
    claims = access_token_claims(token, settings)
    if claims is None or not claims[0].isdigit():
        return False
    subject, expires_at = claims
    async with ws.app.state.session_factory() as session:
        user = await UserRepository(session).get(int(subject))
        if user is None or not user.is_active:
            return False
        repo = AlertRepository(session)
        unread = await repo.unread_count(user.id)
        recent = await repo.recent_unread(user.id, 5)
        conn.user_id = user.id
        conn.expires_at = expires_at
    await conn.send(
        {
            "type": "authenticated", "user_id": user.id, "unread_alerts": unread,
            "recent_unread": [
                {"event_id": e.id, "title": e.title, "severity": e.severity.value if e.severity else None,
                 "created_at": to_utc_iso(e.created_at)} for e in recent  # fmt: skip
            ],
        }
    )  # fmt: skip
    return True


def _names(value: object, *, tickers: bool) -> set[str] | None:
    if not isinstance(value, list):
        return None
    if len(value) > MAX_FILTER_ITEMS or any(not isinstance(v, str) or not v.strip() for v in value):
        return None
    items = {v.strip() for v in value}
    return {i.upper() for i in items} if tickers else {slugify(i) for i in items}


@router.websocket("/ws/market-updates")
async def market_updates(ws: WebSocket) -> None:
    """Live feed. Anyone can listen to public `news` messages (high-impact articles, labelled as
    estimates). Send `{"action":"auth","token":"<JWT>"}` to also receive your private `alert` messages.

    Client messages: `auth`, `subscribe` (`tickers`, `sectors` filters for public news), `unsubscribe`, `ping`.
    Server messages: `hello`, `authenticated`, `subscribed`, `news`, `alert`, `heartbeat`, `pong`, `error`.
    """
    if not _origin_allowed(ws):
        await ws.close(code=1008)
        return
    hub = ws.app.state.hub
    conn = await hub.connect(ws)
    if conn is None:
        return
    failures = 0
    try:
        await conn.send({
            "type": "hello", "server_time": to_utc_iso(utc_now()), "authenticated": False,
            "note": "News impact levels are model estimates, not forecasts. Send {\"action\":\"auth\",\"token\":...} for your alerts.",
        })  # fmt: skip
        while True:
            timeout = HEARTBEAT_SECONDS
            if conn.expires_at is not None:
                remaining = conn.expires_at - time.time()
                if remaining <= 0:
                    conn.user_id = conn.expires_at = None
                    await conn.send({"type": "error", "code": "token_expired"})
                    continue
                timeout = min(timeout, remaining)
            try:
                frame = await asyncio.wait_for(ws.receive(), timeout=timeout)
            except TimeoutError:
                if timeout < HEARTBEAT_SECONDS:
                    continue
                if not await conn.send({"type": "heartbeat", "server_time": to_utc_iso(utc_now())}):
                    break
                continue
            if frame["type"] == "websocket.disconnect":
                break
            raw = frame.get("text")
            if raw is None:
                await conn.send({"type": "error", "code": "text_required"})
                continue
            if len(raw) > MAX_MESSAGE_CHARS:
                await conn.send({"type": "error", "code": "message_too_large"})
                continue
            try:
                msg = json.loads(raw)
                action = msg.get("action") if isinstance(msg, dict) else None
            except (ValueError, RecursionError):
                await conn.send({"type": "error", "code": "invalid_json"})
                continue
            if action == "ping":
                await conn.send({"type": "pong", "server_time": to_utc_iso(utc_now())})
            elif action == "auth":
                conn.user_id = conn.expires_at = None
                token = msg.get("token")
                if isinstance(token, str) and await _authenticate(ws, conn, token):
                    failures = 0
                    continue
                failures += 1
                await conn.send({"type": "error", "code": "unauthorized"})
                if failures >= MAX_AUTH_FAILURES:
                    await ws.close(code=1008)
                    break
            elif action in ("subscribe", "unsubscribe"):
                if action == "subscribe":
                    tickers = _names(msg.get("tickers"), tickers=True)
                    sectors = _names(msg.get("sectors"), tickers=False)
                    if tickers is None and sectors is None:
                        await conn.send({"type": "error", "code": "nothing_to_subscribe"})
                        continue  # the existing subscription is left untouched
                    conn.tickers, conn.sectors = tickers, sectors
                else:
                    conn.tickers = conn.sectors = None
                await conn.send({"type": "subscribed", "tickers": sorted(conn.tickers or []),
                                 "sectors": sorted(conn.sectors or []), "all": conn.tickers is None and conn.sectors is None})  # fmt: skip
            else:
                await conn.send({"type": "error", "code": "unknown_action"})
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("websocket handler failed")
    finally:
        hub.disconnect(conn)

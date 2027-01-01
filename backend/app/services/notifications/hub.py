"""WebSocket connection registry with an optional Redis relay for multi-worker deployments.

Each API process keeps its own connections. Messages are delivered to local connections directly;
with Redis configured they are also published so other workers can deliver to theirs.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket
from redis.asyncio import Redis

from app.services.entity_detection.normalize import slugify

logger = logging.getLogger(__name__)

RELAY_CHANNEL = "stockintel:ws"
SEND_TIMEOUT_SECONDS = 5.0


@dataclass(eq=False)
class Connection:
    ws: WebSocket
    user_id: int | None = None
    expires_at: int | None = None
    tickers: set[str] | None = None  # public news filter; None = everything
    sectors: set[str] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def authorized(self, user_id: int) -> bool:
        return self.user_id == user_id and (
            self.expires_at is None or self.expires_at > time.time()
        )

    async def send(self, message: dict[str, Any], user_id: int | None = None) -> bool:
        try:
            async with self.lock:
                if user_id is not None and not self.authorized(user_id):
                    return False
                await asyncio.wait_for(self.ws.send_json(message), SEND_TIMEOUT_SECONDS)
            return True
        except Exception:  # closed, slow or broken: the caller drops this connection
            return False

    def wants(self, message: dict[str, Any]) -> bool:
        if self.tickers is None and self.sectors is None:
            return True
        tickers = {t.upper() for t in message.get("tickers", [])}
        sectors = {slugify(s) for s in message.get("sectors", [])}
        return bool(
            (self.tickers and tickers & self.tickers) or (self.sectors and sectors & self.sectors)
        )


class MarketHub:
    def __init__(self, max_connections: int, redis: Redis | None = None) -> None:
        self.max_connections = max_connections
        self.redis = redis
        self.connections: set[Connection] = set()
        self._origin = uuid.uuid4().hex
        self._listener: asyncio.Task[None] | None = None

    # --- lifecycle -----------------------------------------------------------------------
    async def start(self) -> None:
        if self.redis is not None and self._listener is None:
            self._listener = asyncio.create_task(self._listen())

    async def stop(self) -> None:
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._listener
            self._listener = None
        for conn in list(self.connections):
            with contextlib.suppress(Exception):
                await conn.ws.close(code=1001)
        self.connections.clear()

    # --- connections ---------------------------------------------------------------------
    async def connect(self, ws: WebSocket) -> Connection | None:
        if len(self.connections) >= self.max_connections:
            await ws.close(code=1013)  # try again later
            return None
        conn = Connection(ws)
        self.connections.add(conn)
        try:
            await ws.accept()
        except BaseException:
            self.disconnect(conn)
            raise
        return conn

    def disconnect(self, conn: Connection) -> None:
        self.connections.discard(conn)

    # --- delivery ------------------------------------------------------------------------
    async def _deliver_local(self, message: dict[str, Any], user_id: int | None) -> int:
        """user_id None = public broadcast to everyone whose filter matches."""
        targets = [
            c
            for c in self.connections
            if (c.authorized(user_id) if user_id is not None else c.wants(message))
        ]
        results = await asyncio.gather(*(c.send(message, user_id) for c in targets))
        for conn, ok in zip(targets, results, strict=True):
            if not ok and (user_id is None or conn.authorized(user_id)):
                self.disconnect(conn)
        return sum(results)

    async def _relay(self, message: dict[str, Any], user_id: int | None) -> bool:
        if self.redis is None:
            return False
        try:
            subscribers = await self.redis.publish(
                RELAY_CHANNEL,
                json.dumps({"origin": self._origin, "user_id": user_id, "message": message}),
            )
            return subscribers > int(self._listener is not None)
        except Exception:
            logger.warning("could not relay websocket message through Redis", exc_info=True)
            return False

    async def send_to_user(self, user_id: int, message: dict[str, Any]) -> tuple[int, bool]:
        """Returns (local connections reached, whether it was relayed to other workers)."""
        return await self._deliver_local(message, user_id), await self._relay(message, user_id)

    async def broadcast(self, message: dict[str, Any]) -> tuple[int, bool]:
        return await self._deliver_local(message, None), await self._relay(message, None)

    async def claim_news(self, article_id: int, ttl_seconds: int) -> bool:
        """One public update across workers sharing the same news database."""
        if self.redis is None:
            return True
        try:
            return bool(
                await self.redis.set(
                    f"{RELAY_CHANNEL}:news:{article_id}", "1", nx=True, ex=ttl_seconds
                )
            )
        except Exception:
            logger.warning("Redis unavailable for news deduplication")
            return True

    async def _listen(self) -> None:
        assert self.redis is not None
        while True:
            pubsub = None
            try:
                pubsub = self.redis.pubsub()
                await pubsub.subscribe(RELAY_CHANNEL)
                while True:
                    # Bound the read so an idle market doesn't trip the client's socket timeout.
                    item = await pubsub.get_message(timeout=1.0)
                    if item is None or item.get("type") != "message":
                        continue
                    try:
                        data = json.loads(item["data"])
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(data, dict) or data.get("origin") == self._origin:
                        continue  # already delivered locally
                    message, user_id = data.get("message"), data.get("user_id")
                    if not isinstance(message, dict):
                        continue
                    if user_id is None and message.get("type") != "news":
                        continue
                    await self._deliver_local(message, user_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("websocket Redis relay interrupted; retrying", exc_info=True)
                await asyncio.sleep(5)
            finally:
                if pubsub is not None:
                    with contextlib.suppress(Exception):
                        await pubsub.aclose()

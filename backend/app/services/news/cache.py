import hashlib
import json
import logging
import time
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


def cache_key(url: str, params: dict[str, str] | None) -> str:
    raw = url + "?" + json.dumps(sorted((params or {}).items()))
    return hashlib.sha256(raw.encode()).hexdigest()


class Cache(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...


class MemoryTTLCache:
    def __init__(self, max_entries: int = 256) -> None:
        self._data: dict[str, tuple[float, str]] = {}
        self._max = max_entries

    async def get(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires, value = item
        if expires <= time.monotonic():
            del self._data[key]
            return None
        return value

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if len(self._data) >= self._max:
            now = time.monotonic()
            self._data = {k: v for k, v in self._data.items() if v[0] > now}
            if len(self._data) >= self._max:
                self._data.pop(next(iter(self._data)))
        self._data[key] = (time.monotonic() + ttl_seconds, value)


class RedisCache:
    """Shared cache; failures are logged and treated as a miss so Redis is never required."""

    def __init__(self, redis: Redis, prefix: str = "newshttp:") -> None:
        self.redis = redis
        self.prefix = prefix

    async def get(self, key: str) -> str | None:
        try:
            return await self.redis.get(self.prefix + key)
        except (RedisError, OSError) as exc:
            logger.warning("cache get failed", extra={"error": str(exc)})
            return None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        try:
            await self.redis.set(self.prefix + key, value, ex=ttl_seconds)
        except (RedisError, OSError) as exc:
            logger.warning("cache set failed", extra={"error": str(exc)})

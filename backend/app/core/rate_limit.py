import asyncio
import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.exceptions import error_response

logger = logging.getLogger(__name__)

EXEMPT_PATHS = {"/api/v1/health", "/docs", "/redoc", "/openapi.json"}


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # seconds; 0 when allowed


class RateLimiter(Protocol):
    async def hit(self, key: str) -> RateLimitResult: ...


class InMemoryRateLimiter:
    """Sliding-window limiter. Per-process only; use Redis when running several workers."""

    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()
        self._last_prune = time.monotonic()

    async def hit(self, key: str) -> RateLimitResult:
        now = time.monotonic()
        async with self._lock:
            if now - self._last_prune > self.window:
                self._prune(now)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, math.ceil(hits[0] + self.window - now))
                return RateLimitResult(False, self.limit, 0, retry_after)
            hits.append(now)
            return RateLimitResult(True, self.limit, self.limit - len(hits), 0)

    def _prune(self, now: float) -> None:
        self._last_prune = now
        for key in [k for k, q in self._hits.items() if not q or q[-1] <= now - self.window]:
            del self._hits[key]


class RedisRateLimiter:
    """Fixed-window limiter shared across processes. Falls back to memory if Redis fails."""

    def __init__(self, redis: Redis, limit: int, window_seconds: int) -> None:
        self.redis = redis
        self.limit = limit
        self.window = window_seconds
        self._fallback = InMemoryRateLimiter(limit, window_seconds)

    async def hit(self, key: str) -> RateLimitResult:
        now = time.time()
        bucket = int(now // self.window)
        redis_key = f"ratelimit:{key}:{bucket}"
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.incr(redis_key)
                pipe.expire(redis_key, self.window)
                count, _ = await pipe.execute()
        except (RedisError, OSError) as exc:
            logger.warning("Rate limiter Redis failure; using in-memory", extra={"error": str(exc)})
            return await self._fallback.hit(key)
        if count > self.limit:
            retry_after = max(1, math.ceil((bucket + 1) * self.window - now))
            return RateLimitResult(False, self.limit, 0, retry_after)
        return RateLimitResult(True, self.limit, self.limit - count, 0)


def client_key(request: Request, trust_proxy_headers: bool) -> str:
    if trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Reads the limiter from `app.state.rate_limiter`, which the lifespan creates."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if (
            limiter is None
            or request.method == "OPTIONS"
            or request.url.path in EXEMPT_PATHS
        ):
            return await call_next(request)

        key = client_key(request, request.app.state.settings.trust_proxy_headers)
        result = await limiter.hit(key)
        if not result.allowed:
            return error_response(
                429,
                "rate_limited",
                "Too many requests. Please retry later.",
                headers={
                    "Retry-After": str(result.retry_after),
                    "X-RateLimit-Limit": str(result.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(result.limit)
        response.headers["X-RateLimit-Remaining"] = str(result.remaining)
        return response

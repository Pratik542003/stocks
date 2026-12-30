import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from app.services.news.cache import Cache, cache_key

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_BACKOFF_SECONDS = 60.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


class HttpError(Exception):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class PoliteHttpClient:
    """HTTP GET with per-host throttling, retries with backoff, and optional response caching.

    Clock and sleep are injectable so tests run instantly.
    """

    def __init__(
        self,
        *,
        user_agent: str,
        timeout: float = 20.0,
        max_retries: int = 3,
        backoff_seconds: float = 1.0,
        cache: Cache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent, "Accept": "*/*"},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )
        self.max_retries = max_retries
        self.backoff = backoff_seconds
        self.cache = cache
        self._sleep = sleep
        self._clock = clock
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._next_allowed: dict[str, float] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _throttle(self, host: str, min_interval: float) -> None:
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._next_allowed.get(host, 0.0) - self._clock()
            if wait > 0:
                await self._sleep(wait)
            self._next_allowed[host] = self._clock() + min_interval

    def _retry_delay(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                return min(float(retry_after), MAX_BACKOFF_SECONDS)
        jitter = random.uniform(0, self.backoff / 2) if self.backoff else 0.0
        return min(self.backoff * (2**attempt) + jitter, MAX_BACKOFF_SECONDS)

    async def get_text(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        min_interval: float = 1.0,
        cache_ttl: int = 0,
    ) -> str:
        key = cache_key(url, params)
        if self.cache and cache_ttl > 0:
            cached = await self.cache.get(key)
            if cached is not None:
                return cached

        host = urlsplit(url).netloc
        last_error: HttpError | None = None
        for attempt in range(self.max_retries + 1):
            await self._throttle(host, min_interval)
            response: httpx.Response | None = None
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.TransportError as exc:
                last_error = HttpError(f"{type(exc).__name__}: {exc}", retryable=True)
            else:
                if response.status_code == 200:
                    if len(response.content) > MAX_RESPONSE_BYTES:
                        raise HttpError("response too large")
                    text = response.text
                    if self.cache and cache_ttl > 0:
                        await self.cache.set(key, text, cache_ttl)
                    return text
                retryable = response.status_code in RETRYABLE_STATUS
                last_error = HttpError(
                    f"HTTP {response.status_code}", status=response.status_code, retryable=retryable
                )

            if not last_error.retryable or attempt == self.max_retries:
                break
            delay = self._retry_delay(attempt, response)
            logger.warning(
                "retrying request",
                extra={"host": host, "attempt": attempt + 1, "delay": round(delay, 2),
                       "reason": str(last_error)},
            )  # fmt: skip
            await self._sleep(delay)

        assert last_error is not None
        raise last_error

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings

logger = logging.getLogger(__name__)


async def create_redis(settings: Settings) -> Redis | None:
    """Return a connected Redis client, or None if Redis is unconfigured or unreachable."""
    if not settings.redis_url:
        return None
    client = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=settings.health_check_timeout_seconds,
        socket_timeout=settings.health_check_timeout_seconds,
    )
    try:
        await client.ping()
    except (RedisError, OSError) as exc:
        logger.warning("Redis unavailable; continuing without it", extra={"error": str(exc)})
        await client.aclose()
        return None
    logger.info("Redis connected")
    return client

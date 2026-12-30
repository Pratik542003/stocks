import logging
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from app.services.news.http_client import HttpError, PoliteHttpClient

logger = logging.getLogger(__name__)

ROBOTS_TTL_SECONDS = 24 * 3600
ROBOTS_FAILURE_TTL_SECONDS = 600


class RobotsChecker:
    """Honours robots.txt (RFC 9309): 4xx means allowed, an unreachable file (5xx/network)
    means disallowed, and results are cached per host."""

    def __init__(self, http: PoliteHttpClient, user_agent_token: str = "StockIntelBot") -> None:
        self.http = http
        self.token = user_agent_token
        self._cache: dict[str, tuple[float, RobotFileParser | None]] = {}

    async def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        now = time.monotonic()
        entry = self._cache.get(origin)
        if entry is None or entry[0] <= now:
            entry = await self._load(origin, now)
            self._cache[origin] = entry
        parser = entry[1]
        if parser is None:
            return False
        return parser.can_fetch(self.token, url)

    async def _load(self, origin: str, now: float) -> tuple[float, RobotFileParser | None]:
        parser = RobotFileParser()
        try:
            text = await self.http.get_text(f"{origin}/robots.txt", min_interval=1.0)
        except HttpError as exc:
            if exc.status is not None and 400 <= exc.status < 500:
                parser.parse([])  # no robots.txt: everything allowed
                return now + ROBOTS_TTL_SECONDS, parser
            logger.warning("robots.txt unreachable; treating as disallowed",
                           extra={"origin": origin, "error": str(exc)})  # fmt: skip
            return now + ROBOTS_FAILURE_TTL_SECONDS, None
        parser.parse(text.splitlines())
        return now + ROBOTS_TTL_SECONDS, parser

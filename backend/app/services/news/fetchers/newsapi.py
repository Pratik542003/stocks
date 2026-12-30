import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.services.news.http_client import HttpError, PoliteHttpClient
from app.services.news.text import clean_text, parse_published
from app.services.news.types import Fetcher, FetchOutput, RawArticle, SourceUnavailable

logger = logging.getLogger(__name__)

NEWSAPI_URL = "https://newsapi.org/v2/everything"


class NewsApiFetcher(Fetcher):
    """NewsAPI.org `everything` endpoint. Optional: needs NEWSAPI_KEY.

    The free developer plan is limited (delayed articles, short history, development use
    only); check NewsAPI's terms before relying on it in production.
    """

    def __init__(
        self, config: dict[str, Any], http: PoliteHttpClient, *, api_key: str | None, cache_ttl: int
    ) -> None:
        self.query: str = config["query"]
        self.page_size = int(config.get("page_size", 100))
        self.api_key = api_key
        self.http = http
        self.cache_ttl = cache_ttl

    async def fetch(self, *, since: datetime, until: datetime | None) -> FetchOutput:
        if not self.api_key:
            raise SourceUnavailable("NEWSAPI_KEY is not configured")
        params = {
            "q": self.query,
            "language": "en",
            "sortBy": "publishedAt",
            "pageSize": str(min(self.page_size, 100)),
            "from": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if until:
            params["to"] = until.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")
        out = FetchOutput()
        try:
            text = await self.http.get_text(
                NEWSAPI_URL,
                params=params,
                headers={"X-Api-Key": self.api_key},
                min_interval=1.0,
                cache_ttl=self.cache_ttl,
            )
            payload = json.loads(text)
        except HttpError as exc:
            out.errors.append(f"newsapi request failed: {exc}")
            return out
        except json.JSONDecodeError:
            out.errors.append("newsapi returned invalid JSON")
            return out

        if payload.get("status") != "ok":
            out.errors.append(f"newsapi error: {payload.get('code', 'unknown')}")
            return out
        for item in payload.get("articles", []):
            title = clean_text(item.get("title"), 500)
            parsed = parse_published(item.get("publishedAt"))
            if not title or title == "[Removed]" or not item.get("url") or parsed is None:
                out.skipped_invalid += 1
                continue
            out.articles.append(
                RawArticle(
                    title=title,
                    url=item["url"],
                    published_at=parsed[0],
                    summary=clean_text(item.get("description"), 5000) or None,
                    content=clean_text(item.get("content"), 20000) or None,
                    author=clean_text(item.get("author"), 200) or None,
                    publisher=(item.get("source") or {}).get("name"),
                )
            )
        return out

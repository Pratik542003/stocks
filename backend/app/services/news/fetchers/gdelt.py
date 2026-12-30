import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.services.news.http_client import HttpError, PoliteHttpClient
from app.services.news.text import clean_text
from app.services.news.types import Fetcher, FetchOutput, RawArticle

logger = logging.getLogger(__name__)

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_GDELT_FMT = "%Y%m%d%H%M%S"


class GdeltFetcher(Fetcher):
    """GDELT DOC 2.0 article search (free, roughly the last 3 months).

    GDELT reports `seendate`, the time it first saw the article. That is never earlier than
    the real publication time, so it is conservative for look-ahead purposes; it is labelled
    in the metadata. GDELT asks for at most one request per 5 seconds.
    """

    def __init__(self, config: dict[str, Any], http: PoliteHttpClient, *, cache_ttl: int) -> None:
        self.queries: list[str] = config["queries"]
        self.max_records = int(config.get("max_records", 100))
        self.min_interval = float(config.get("min_interval_seconds", 6))
        self.http = http
        self.cache_ttl = cache_ttl

    async def fetch(self, *, since: datetime, until: datetime | None) -> FetchOutput:
        out = FetchOutput()
        end = until or datetime.now(UTC)
        for query in self.queries:
            params = {
                "query": query,
                "mode": "ArtList",
                "format": "json",
                "maxrecords": str(min(self.max_records, 250)),
                "sort": "datedesc",
                "startdatetime": since.astimezone(UTC).strftime(_GDELT_FMT),
                "enddatetime": end.astimezone(UTC).strftime(_GDELT_FMT),
            }
            try:
                text = await self.http.get_text(
                    GDELT_URL,
                    params=params,
                    min_interval=self.min_interval,
                    cache_ttl=self.cache_ttl,
                )
            except HttpError as exc:
                out.errors.append(f"gdelt query failed: {exc}")
                continue
            self._parse(text, out)
        return out

    def _parse(self, text: str, out: FetchOutput) -> None:
        body = text.strip()
        if not body:
            return  # GDELT returns an empty body when nothing matches
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            out.errors.append(f"gdelt returned non-JSON: {body[:80]!r}")
            return
        for item in payload.get("articles", []):
            title = clean_text(item.get("title"), 500)
            url = item.get("url")
            try:
                seen = datetime.strptime(item["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            except (KeyError, ValueError):
                seen = None
            if not title or not url or seen is None:
                out.skipped_invalid += 1
                continue
            language = (item.get("language") or "English")[:2].lower()
            out.articles.append(
                RawArticle(
                    title=title,
                    url=url,
                    published_at=seen,
                    language=language,
                    publisher=item.get("domain"),
                    metadata={
                        "published_at_basis": "gdelt_seendate",
                        "source_country": item.get("sourcecountry"),
                    },
                )
            )

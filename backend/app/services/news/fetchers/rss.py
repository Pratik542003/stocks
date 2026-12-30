import logging
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from app.services.news.http_client import HttpError, PoliteHttpClient
from app.services.news.robots import RobotsChecker
from app.services.news.text import clean_text, parse_published
from app.services.news.types import Fetcher, FetchOutput, RawArticle

logger = logging.getLogger(__name__)

_DATE_FIELDS = ("pubdate", "published", "updated", "date")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _item_fields(item: ET.Element) -> dict[str, str]:
    """First non-empty value per child element (namespace-insensitive), handling Atom links."""
    fields: dict[str, str] = {}
    for child in item:
        name = _local(child.tag)
        if name == "link":
            href = child.get("href")
            rel = child.get("rel")
            if href and rel in (None, "alternate") and "link" not in fields:
                fields["link"] = href.strip()
                continue
        text = "".join(child.itertext()).strip()
        if text and name not in fields:
            fields[name] = text
    return fields


def parse_feed(
    xml_text: str, *, default_tz: str, publisher: str | None, max_items: int
) -> FetchOutput:
    out = FetchOutput()
    try:
        root = SafeET.fromstring(xml_text.lstrip("\ufeff").strip())
    except (ET.ParseError, DefusedXmlException) as exc:
        out.errors.append(f"invalid feed XML: {type(exc).__name__}")
        return out

    items = [el for el in root.iter() if _local(el.tag) in ("item", "entry")][:max_items]
    for item in items:
        fields = _item_fields(item)
        title = clean_text(fields.get("title"), 500)
        guid = fields.get("guid", "")
        link = fields.get("link") or (guid if guid.startswith("http") else "")
        raw_date = next((fields[f] for f in _DATE_FIELDS if f in fields), None)
        parsed = parse_published(raw_date, default_tz)
        if not title or not link or parsed is None:
            out.skipped_invalid += 1
            continue
        published_at, precision = parsed
        summary = clean_text(fields.get("description") or fields.get("summary"), 5000) or None
        content = clean_text(fields.get("encoded") or fields.get("content"), 20000) or None
        out.articles.append(
            RawArticle(
                title=title,
                url=link,
                published_at=published_at,
                summary=summary,
                content=content,
                author=clean_text(fields.get("creator") or fields.get("author"), 200) or None,
                publisher=publisher,
                precision=precision,
                metadata={"raw_published": raw_date},
            )
        )
    return out


class RssFetcher(Fetcher):
    """RSS 2.0 / Atom feeds. A failing feed is reported but does not stop the others."""

    def __init__(
        self,
        config: dict[str, Any],
        http: PoliteHttpClient,
        *,
        cache_ttl: int,
        robots: RobotsChecker | None,
    ) -> None:
        self.feeds: list[dict[str, str]] = config.get("feeds", [])
        self.default_tz: str = config.get("default_tz", "UTC")
        self.min_interval: float = float(config.get("min_interval_seconds", 2))
        self.max_items: int = int(config.get("max_items_per_feed", 200))
        self.http = http
        self.cache_ttl = cache_ttl
        self.robots = robots

    async def fetch(self, *, since: datetime, until: datetime | None) -> FetchOutput:
        combined = FetchOutput()
        for feed in self.feeds:
            url, label = feed["url"], feed.get("label")
            try:
                if self.robots is not None and not await self.robots.allowed(url):
                    combined.errors.append(f"{label or url}: disallowed by robots.txt")
                    continue
                text = await self.http.get_text(
                    url, min_interval=self.min_interval, cache_ttl=self.cache_ttl
                )
            except HttpError as exc:
                combined.errors.append(f"{label or url}: {exc}")
                continue
            parsed = parse_feed(
                text,
                default_tz=feed.get("default_tz", self.default_tz),
                publisher=label,
                max_items=self.max_items,
            )
            combined.articles.extend(parsed.articles)
            combined.skipped_invalid += parsed.skipped_invalid
            combined.errors.extend(f"{label or url}: {e}" for e in parsed.errors)
        return combined

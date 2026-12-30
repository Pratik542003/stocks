from dataclasses import dataclass
from typing import Any

from app.models.news import NewsSource
from app.services.news.fetchers.gdelt import GdeltFetcher
from app.services.news.fetchers.newsapi import NewsApiFetcher
from app.services.news.fetchers.rss import RssFetcher
from app.services.news.fetchers.sample import SampleFetcher
from app.services.news.http_client import PoliteHttpClient
from app.services.news.robots import RobotsChecker
from app.services.news.types import Fetcher

# Defaults live in code; a source's `config` JSON in the database overrides them key by key.
# Only feeds verified to respond are listed. PIB and Moneycontrol block automated clients
# (HTTP 403) and NSE/BSE restrict scraping, so they are intentionally not fetched.
DEFAULT_SOURCE_CONFIG: dict[str, dict[str, Any]] = {
    "rbi": {
        "default_tz": "Asia/Kolkata",  # RBI feeds omit the timezone
        "feeds": [
            {"label": "RBI Press Releases", "url": "https://www.rbi.org.in/pressreleases_rss.xml"},
            {"label": "RBI Notifications", "url": "https://rbi.org.in/notifications_rss.xml"},
        ],
    },
    "sebi": {
        "default_tz": "Asia/Kolkata",
        "feeds": [{"label": "SEBI", "url": "https://www.sebi.gov.in/sebirss.xml"}],
    },
    "fed": {
        "default_tz": "UTC",
        "feeds": [
            {
                "label": "Federal Reserve Press Releases",
                "url": "https://www.federalreserve.gov/feeds/press_all.xml",
            },
        ],
    },
    "rss-markets": {
        "default_tz": "Asia/Kolkata",
        "feeds": [
            {
                "label": "Economic Times Markets",
                "url": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
            },
            {"label": "Mint Markets", "url": "https://www.livemint.com/rss/markets"},
        ],
    },
    "gdelt": {
        "queries": [
            '(RBI OR SEBI OR Sensex OR Nifty OR "Indian stock market" OR "Reserve Bank of India") '
            "sourcecountry:IN sourcelang:english",
            '("Federal Reserve" OR "crude oil" OR OPEC OR "Brent crude") sourcelang:english',
        ],
        "max_records": 100,
        "min_interval_seconds": 6,
    },
    "newsapi": {
        "query": '(RBI OR SEBI OR Sensex OR Nifty OR "Indian stock market" OR "Reserve Bank of India")',
        "page_size": 100,
    },
}


def source_config(source: NewsSource) -> dict[str, Any]:
    return {**DEFAULT_SOURCE_CONFIG.get(source.slug, {}), **(source.config or {})}


@dataclass
class FetcherFactory:
    http: PoliteHttpClient
    robots: RobotsChecker | None
    cache_ttl: int
    newsapi_key: str | None

    def build(self, source: NewsSource) -> Fetcher | None:
        """Return a fetcher for the source, or None if this source has no automated fetcher."""
        if source.slug == "sample":
            return SampleFetcher()
        config = source_config(source)
        if source.slug == "gdelt":
            return GdeltFetcher(config, self.http, cache_ttl=self.cache_ttl)
        if source.slug == "newsapi":
            return NewsApiFetcher(
                config, self.http, api_key=self.newsapi_key, cache_ttl=self.cache_ttl
            )
        if config.get("feeds"):
            return RssFetcher(config, self.http, cache_ttl=self.cache_ttl, robots=self.robots)
        return None

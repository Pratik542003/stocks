"""Synthetic offline fixtures. NOT real news.

Every title is prefixed "[SAMPLE]" and rows are stored with is_sample=true. `labels` are
hand-written expectations for tests in later phases, not model output. Named companies only
appear in neutral or positive scenarios.
"""

from datetime import UTC, datetime
from typing import Any

from app.services.news.text import parse_published
from app.services.news.types import Fetcher, FetchOutput, RawArticle

SAMPLE_ARTICLES: list[dict[str, Any]] = [
    {
        "title": "[SAMPLE] RBI announces repo rate reduction of 25 bps",
        "summary": "Synthetic monetary policy announcement used to test event classification and sector mapping.",
        "published_at": "2026-12-01T10:00:00+05:30",
        "url": "https://sample.invalid/news/rbi-repo-cut",
        "publisher": "Sample Wire A",
        "labels": {"event": "RBI Monetary Policy", "tickers": [], "sectors": ["Banking", "Real Estate", "Automobile"], "sentiment": "Positive"},
    },
    {
        "title": "[SAMPLE] RBI announces repo rate reduction of 25 bps today",
        "summary": "Synthetic near-duplicate of the previous article from another publisher; tests duplicate linking.",
        "published_at": "2026-12-01T10:12:00+05:30",
        "url": "https://sample.invalid/news/rbi-repo-cut-b",
        "publisher": "Sample Wire B",
        "labels": {"event": "RBI Monetary Policy", "tickers": [], "sectors": ["Banking", "Real Estate", "Automobile"], "sentiment": "Positive", "duplicate_of": "https://sample.invalid/news/rbi-repo-cut"},
    },
    {
        "title": "[SAMPLE] TCS reports quarterly profit above estimates",
        "summary": "Synthetic quarterly results headline mentioning an NSE-listed IT company.",
        "published_at": "2026-12-01T16:30:00+05:30",
        "url": "https://sample.invalid/news/tcs-results",
        "publisher": "Sample Wire A",
        "labels": {"event": "Quarterly Results", "tickers": ["TCS"], "sectors": ["IT"], "sentiment": "Positive"},
    },
    {
        "title": "[SAMPLE] Tata Motors reports strong monthly passenger vehicle sales",
        "summary": "Synthetic headline mentioning an automobile company.",
        "published_at": "2026-12-01T18:00:00+05:30",
        "url": "https://sample.invalid/news/tata-motors-sales",
        "publisher": "Sample Wire A",
        "labels": {"event": "Corporate Earnings", "tickers": ["TATAMOTORS"], "sectors": ["Automobile"], "sentiment": "Positive"},
    },
    {
        "title": "[SAMPLE] Infosys bags multi-year deal from European client",
        "summary": "Synthetic order-win headline.",
        "published_at": "2026-12-02T09:45:00+05:30",
        "url": "https://sample.invalid/news/infosys-deal",
        "publisher": "Sample Wire B",
        "labels": {"event": "Order Wins", "tickers": ["INFY"], "sectors": ["IT"], "sentiment": "Positive"},
    },
    {
        "title": "[SAMPLE] Brent crude surges on supply disruption fears",
        "summary": "Synthetic crude oil move; tests event-to-sector relationships (aviation negative, producers positive).",
        "published_at": "2026-12-02T14:20:00+05:30",
        "url": "https://sample.invalid/news/crude-surge",
        "publisher": "Sample Wire A",
        "labels": {"event": "Crude Oil Prices", "tickers": [], "sectors": ["Aviation", "Oil and Gas"], "sentiment": "Negative"},
    },
    {
        "title": "[SAMPLE] US Federal Reserve holds rates steady, signals cautious outlook",
        "summary": "Synthetic global central bank announcement.",
        "published_at": "2026-12-02T23:30:00+05:30",
        "url": "https://sample.invalid/news/fed-hold",
        "publisher": "Sample Wire B",
        "labels": {"event": "US Federal Reserve Policy", "tickers": [], "sectors": ["IT", "Financial Services"], "sentiment": "Neutral"},
    },
    {
        "title": "[SAMPLE] SEBI tightens margin norms for derivatives trading",
        "summary": "Synthetic regulatory announcement.",
        "published_at": "2026-12-03T11:15:00+05:30",
        "url": "https://sample.invalid/news/sebi-margin",
        "publisher": "Sample Wire A",
        "labels": {"event": "Regulatory Actions", "tickers": [], "sectors": ["Financial Services"], "sentiment": "Neutral"},
    },
    {
        "title": "[SAMPLE] Rupee slips against dollar as oil prices climb",
        "summary": "Synthetic currency movement headline.",
        "published_at": "2026-12-03T12:40:00+05:30",
        "url": "https://sample.invalid/news/rupee-slips",
        "publisher": "Sample Wire B",
        "labels": {"event": "Currency Movements", "tickers": [], "sectors": ["IT", "Aviation"], "sentiment": "Negative"},
    },
    {
        "title": "[SAMPLE] Union Budget proposes higher allocation for infrastructure and defence",
        "summary": "Synthetic budget headline touching several sectors.",
        "published_at": "2026-12-03T13:00:00+05:30",
        "url": "https://sample.invalid/news/budget-infra-defence",
        "publisher": "Sample Wire B",
        "labels": {"event": "Union Budget", "tickers": [], "sectors": ["Infrastructure", "Defence"], "sentiment": "Positive"},
    },
    {
        "title": "[SAMPLE] Mainboard IPO opens for subscription; price band announced",
        "summary": "Synthetic IPO headline.",
        "published_at": "2026-12-04T09:15:00+05:30",
        "url": "https://sample.invalid/news/ipo-opens",
        "publisher": "Sample Wire B",
        "labels": {"event": "IPOs", "tickers": [], "sectors": [], "sentiment": "Neutral"},
    },
    {
        "title": "[SAMPLE] Larsen & Toubro secures new orders in infrastructure segment",
        "summary": "Synthetic order-win headline using an ampersand company name.",
        "published_at": "2026-12-04T10:30:00+05:30",
        "url": "https://sample.invalid/news/lt-orders",
        "publisher": "Sample Wire B",
        "labels": {"event": "Order Wins", "tickers": ["LT"], "sectors": ["Infrastructure"], "sentiment": "Positive"},
    },
    {
        "title": "[SAMPLE] Lt Governor inaugurates new metro line extension",
        "summary": "Synthetic false-positive trap: 'Lt' is a title (Lieutenant), not Larsen & Toubro. Entity detection must NOT match.",
        "published_at": "2026-12-04T12:00:00+05:30",
        "url": "https://sample.invalid/news/lt-governor",
        "publisher": "Sample Wire A",
        "labels": {"event": "Other", "tickers": [], "sectors": [], "sentiment": "Neutral"},
    },
    {
        "title": "[SAMPLE] FIIs net sellers for third straight session while DIIs buy equities",
        "summary": "Synthetic institutional flow headline.",
        "published_at": "2026-12-04T17:30:00+05:30",
        "url": "https://sample.invalid/news/fii-dii",
        "publisher": "Sample Wire A",
        "labels": {"event": "FII and DII Activity", "tickers": [], "sectors": [], "sentiment": "Neutral"},
    },
]  # fmt: skip


class SampleFetcher(Fetcher):
    """Serves the bundled fixtures through the normal ingestion pipeline (no network).

    Articles carry no summary so that sentiment is judged from the headline alone; the
    explanatory note for each fixture is kept in metadata.
    """

    async def fetch(self, *, since: datetime, until: datetime | None) -> FetchOutput:
        out = FetchOutput()
        for item in SAMPLE_ARTICLES:
            parsed = parse_published(item["published_at"])
            assert parsed is not None
            out.articles.append(
                RawArticle(
                    title=item["title"],
                    url=item["url"],
                    published_at=parsed[0].astimezone(UTC),
                    summary=None,
                    publisher=item["publisher"],
                    metadata={"sample_labels": item["labels"], "note": item["summary"]},
                )
            )
        return out

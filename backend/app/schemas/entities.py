from typing import Literal

from pydantic import Field

from app.models.enums import MentionType, SentimentLabel
from app.schemas.common import APIModel, UTCDatetime
from app.schemas.entity_base import DetectedCompany, DetectedSector  # noqa: F401
from app.schemas.impact import AssessmentRead
from app.schemas.news import NewsArticleRead
from app.schemas.sentiment import SENTIMENT_NOTE

ENTITY_NOTE = (
    "Detections are model/rule-based and can be wrong. `confidence` is our belief that the text "
    "refers to the company; `relevance` is how central it is to the article. Neither is a probability."
)


class AliasRead(APIModel):
    alias: str
    alias_type: str
    is_ambiguous: bool


class SectorBrief(APIModel):
    name: str
    slug: str


class StockRead(APIModel):
    ticker: str
    name: str
    isin: str | None
    bse_code: str | None
    nse_industry: str | None
    sector: SectorBrief | None
    indices: list[str] = Field(description="Any of NIFTY50, NIFTYBANK, SENSEX")
    is_active: bool


class StockDetail(StockRead):
    provider_symbol: str | None
    aliases: list[AliasRead]


class SectorRead(APIModel):
    name: str
    slug: str
    description: str | None
    index_symbol: str | None
    company_count: int
    article_count: int = Field(description="Articles tagged with this sector so far")


class RejectedCandidateRead(APIModel):
    ticker: str
    text: str
    reason: str


class AnalyzeEntitiesRequest(APIModel):
    title: str = Field(min_length=1, max_length=500)
    summary: str | None = Field(None, max_length=5000)


class AnalyzeEntitiesResponse(APIModel):
    detector_version: str
    companies: list[DetectedCompany]
    sectors: list[DetectedSector]
    rejected: list[RejectedCandidateRead] = Field(description="Matches discarded as likely false positives, with reasons")
    note: str = ENTITY_NOTE


class EntityRunRequest(APIModel):
    limit: int | None = Field(None, ge=1, le=2000)


class EntityRunResult(APIModel):
    analyzed: int
    remaining: int
    companies_found: int
    articles_with_companies: int
    detector_version: str
    duration_ms: float


class StockNewsItem(NewsArticleRead):
    relevance: float
    match_type: MentionType


class AssessmentItem(AssessmentRead):
    """One estimate for one article, with the article's identity and its tone alongside."""

    article_id: int
    headline: str
    published_at: UTCDatetime
    source: str
    event_variant: str | None = None
    sentiment: SentimentLabel | None = Field(None, description="Tone of the wording; may differ from `direction`")


class DailySentiment(APIModel):
    date: str = Field(description="Calendar date in IST (Asia/Kolkata)")
    article_count: int
    avg_sentiment_score: float | None


class SentimentTimeline(APIModel):
    subject_type: Literal["stock", "sector", "market"]
    subject: str
    window_days: int
    min_relevance: float
    article_count: int
    scored_article_count: int
    weighted_avg_sentiment_score: float | None = Field(None, description="-100..+100, weighted by relevance")
    avg_confidence: float | None
    label_counts: dict[SentimentLabel, int]
    daily: list[DailySentiment]
    first_article_at: UTCDatetime | None
    last_article_at: UTCDatetime | None
    note: str = SENTIMENT_NOTE

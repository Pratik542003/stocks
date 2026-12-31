from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, computed_field

from app.models.enums import EventType, ImpactLevel, SourceType
from app.schemas.common import APIModel, UTCDatetime
from app.schemas.entity_base import DetectedCompany, DetectedSector
from app.schemas.impact import ImpactAnalysisRead
from app.schemas.sentiment import SentimentDetail, SentimentSummary


class NewsSourceBrief(APIModel):
    id: int
    slug: str
    name: str
    source_type: SourceType


class NewsSourceRead(NewsSourceBrief):
    credibility_score: float
    is_active: bool
    requires_api_key: bool
    fetch_interval_minutes: int
    license_notes: str | None
    last_fetched_at: UTCDatetime | None
    last_success_at: UTCDatetime | None
    last_status: str | None
    last_error: str | None


class NewsArticleRead(APIModel):
    id: int
    title: str
    summary: str | None
    url: str
    source: NewsSourceBrief
    published_at: UTCDatetime
    fetched_at: UTCDatetime
    author: str | None
    language: str
    # True for bundled synthetic fixtures; never real news.
    is_sample: bool
    duplicate_of_id: int | None
    # Null until the article has been analysed (see POST /sentiment/run).
    sentiment: SentimentSummary | None = None
    # Tracked-universe companies and sectors detected in the article (empty until analysed).
    companies: list[DetectedCompany] = []
    sectors: list[DetectedSector] = []
    # Primary event and the strongest estimated impact (null until analysed; estimates, not facts).
    event_type: EventType | None = None
    event_variant: str | None = None
    impact_level: ImpactLevel | None = None
    affected_sectors: list[str] = []

    raw_metadata: Annotated[dict, Field(exclude=True)]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def publisher(self) -> str | None:
        return self.raw_metadata.get("publisher")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def published_at_precision(self) -> Literal["datetime", "date"]:
        """"date" means the source gave only a day; treat the time as unknown (end of day)."""
        return "date" if self.raw_metadata.get("published_at_precision") == "date" else "datetime"


class NewsArticleDetail(NewsArticleRead):
    content: str | None
    sentiment: SentimentDetail | None = None
    impact: ImpactAnalysisRead | None = None


class IngestRequest(APIModel):
    sources: list[str] | None = Field(
        default=None, description="Source slugs; omit to ingest all active sources."
    )
    since: datetime | None = Field(
        default=None, description="Historical backfill start (timezone-aware). Only sources with history (GDELT, NewsAPI) honour it."
    )
    until: datetime | None = None


class IngestResult(APIModel):
    source: str
    status: Literal["success", "partial", "failed", "skipped"]
    fetched: int
    inserted: int
    duplicates_linked: int
    skipped_existing: int
    skipped_invalid: int
    skipped_out_of_range: int
    errors: list[str]
    duration_ms: float

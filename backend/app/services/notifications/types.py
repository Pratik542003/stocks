from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.models.enums import DeliveryStatus, EventType, ImpactLevel


@dataclass(frozen=True, slots=True)
class Notification:
    """Channel-independent content of one alert."""

    title: str
    body: str  # plain text, short
    severity: str | None = None
    url: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    channel: str
    status: DeliveryStatus
    detail: str | None = None
    attempts: int = 1


@dataclass(frozen=True, slots=True)
class AssessmentFact:
    company_id: int | None
    sector_id: int | None
    level: ImpactLevel
    rank: int
    direction: str
    relation: str


@dataclass(slots=True)
class ArticleFacts:
    """Everything the alert rules need to know about one analysed article."""

    id: int
    title: str
    url: str
    source_slug: str
    source_name: str
    published_at: datetime
    tone: str | None = None  # model reading of the wording (not a price view)
    sentiment_score: float | None = None  # -100..+100
    primary_event: EventType | None = None
    companies: dict[int, float] = field(default_factory=dict)  # company_id -> relevance 0..1
    sectors: dict[int, float] = field(default_factory=dict)  # sector_id -> score 0..1
    assessments: list[AssessmentFact] = field(default_factory=list)
    tickers: dict[int, str] = field(default_factory=dict)  # company_id -> ticker
    sector_names: dict[int, str] = field(default_factory=dict)  # sector_id -> name
    company_sectors: dict[int, int] = field(default_factory=dict)
    is_sample: bool = False
    analyzed_at: datetime | None = None  # when the impact stage finished for this article

    @property
    def top_level(self) -> ImpactLevel | None:
        return max(self.assessments, key=lambda a: a.rank).level if self.assessments else None


@dataclass(frozen=True, slots=True)
class Scope:
    """The stocks and sectors on a watchlist."""

    company_ids: frozenset[int]
    sector_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class RuleSnapshot:
    """The parts of an alert rule the matcher needs (decoupled from the ORM object)."""

    id: int
    trigger: str
    min_rank: int | None
    min_abs_sentiment: float | None
    sentiment_change: float | None
    watchlist_id: int | None


@dataclass(slots=True)
class Hit:
    trigger: str
    dedupe_key: str
    severity: ImpactLevel | None
    title: str
    message: str
    company_id: int | None = None
    sector_id: int | None = None
    article_id: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)

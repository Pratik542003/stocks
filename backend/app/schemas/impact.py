from typing import Literal

from pydantic import Field

from app.core.constants import FINANCIAL_DISCLAIMER
from app.models.enums import (
    ClassificationMethod,
    Direction,
    EventType,
    ImpactLevel,
    SentimentLabel,
    TimeHorizon,
)
from app.schemas.common import APIModel

IMPACT_BASIS = (
    "Rule-based expectation: the event type and what it did (for example a rate cut or a crude "
    "price rise) are mapped to usual sector and company effects by editable rules. It is not a "
    "price forecast, not learned from price data, and may be wrong. Historical validation arrives "
    "with the backtesting phase."
)
TONE_VS_IMPACT = (
    "`sentiment` is the tone of the wording; `direction` is the expected market effect. They can "
    "disagree, for example a rate cut can read negative but is usually good for banks and housing."
)


class EventSummary(APIModel):
    event_type: EventType
    confidence: float
    variant: str | None = Field(None, description="What the event did, e.g. easing, rising, beat")
    method: ClassificationMethod
    is_primary: bool
    magnitude: float | None = Field(None, description="0..1 size of the move when the text states it")
    is_hedged: bool = Field(False, description="Reported as an expectation rather than a fact")
    matched_keywords: list[str] = []


class AssessmentRead(APIModel):
    target_type: Literal["stock", "sector"]
    ticker: str | None = None
    company_name: str | None = None
    sector: str | None = None
    direction: Direction
    impact: ImpactLevel
    confidence: float = Field(description="Rule-engine certainty; not a calibrated probability")
    time_horizon: TimeHorizon
    relation: Literal["direct", "sector"] = Field(description="direct: named in the news; sector: reached through its sector")
    event_type: EventType | None
    reasoning: str
    severity_score: float | None = Field(None, description="0..1 numeric basis of `impact`")
    relevance: float | None = None
    is_estimate: bool = True
    evidence: list[str] | None = None


class AffectedStock(APIModel):
    ticker: str
    name: str | None
    direction: Direction
    impact: ImpactLevel
    confidence: float
    relation: Literal["direct", "sector"]
    reason: str


class ImpactAnalysisRead(APIModel):
    """Shaped like the example in the project brief."""

    headline: str
    sentiment: SentimentLabel | None = None
    sentiment_score: float | None = Field(None, description="-100..+100 tone of the wording")
    confidence: float | None = Field(None, description="Confidence of the strongest estimate")
    event_type: EventType | None
    event_variant: str | None = None
    impact_level: ImpactLevel
    affected_sectors: list[str]
    affected_stocks: list[AffectedStock]
    time_horizon: TimeHorizon | None
    is_illustrative: bool = Field(description="True for ad-hoc text analysis, false for stored articles")
    is_estimate: bool = True
    assessments: list[AssessmentRead]
    notes: list[str] = []
    tone_note: str | None = Field(None, description="Set when the tone and the expected effect disagree")
    basis: str = IMPACT_BASIS
    tone_vs_impact: str = TONE_VS_IMPACT
    disclaimer: str = FINANCIAL_DISCLAIMER


class EventTypeInfo(APIModel):
    event_type: EventType
    scope: Literal["macro", "policy", "company"]
    importance: float = Field(description="Editorial prior 0..1 for how market-moving this event usually is")
    typical_horizon: TimeHorizon
    variants: list[str]
    variant_description: str
    description: str
    article_count: int = Field(description="Stored articles whose primary event is this type")


class AnalyzeImpactRequest(APIModel):
    title: str = Field(min_length=1, max_length=500)
    summary: str | None = Field(None, max_length=5000)
    source: str | None = Field(None, max_length=40, description="Source slug (e.g. rbi, sebi, fed) used for small priors")
    source_credibility: float = Field(0.7, ge=0, le=1, description="Weight of the source; official sources are about 0.95")


class ImpactRunRequest(APIModel):
    limit: int | None = Field(None, ge=1, le=2000)
    redo: bool = Field(False, description="Re-assess recent articles even if already done (e.g. after sentiment arrived)")


class ImpactRunResult(APIModel):
    events_analyzed: int
    events_remaining: int
    articles_with_event: int
    impact_analyzed: int
    impact_remaining: int
    assessments: int
    classifier_version: str
    engine_version: str
    duration_ms: float


class RuleEffect(APIModel):
    sector: str
    direction: Direction
    strength: float
    rationale: str
    only: list[str] = []


class RuleSet(APIModel):
    event_type: EventType
    variant: str
    sector_effects: list[RuleEffect]
    company_overrides: dict[str, RuleEffect] = {}

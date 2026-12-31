from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, JSONDict, TimestampMixin, enum_column
from app.models.enums import (
    ClassificationMethod,
    Direction,
    EventType,
    ImpactLevel,
    SentimentLabel,
    TimeHorizon,
)
from app.models.market import Company, Sector
from app.models.news import NewsArticle


class ModelVersion(TimestampMixin, Base):
    """Registry of every model/ruleset that produced stored predictions, for reproducibility."""

    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("name", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))  # e.g. "finbert", "event-rules"
    version: Mapped[str] = mapped_column(String(60))
    task: Mapped[str] = mapped_column(String(60))  # sentiment | event | entity | impact
    artifact_uri: Mapped[str | None] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[JSONDict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class SentimentResult(TimestampMixin, Base):
    __tablename__ = "sentiment_results"
    __table_args__ = (
        UniqueConstraint("article_id", "model_version_id"),
        CheckConstraint(
            "prob_positive BETWEEN 0 AND 1 AND prob_negative BETWEEN 0 AND 1 "
            "AND prob_neutral BETWEEN 0 AND 1",
            name="probabilities_range",
        ),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("sentiment_score IS NULL OR sentiment_score BETWEEN -100 AND 100", name="score_range"),
        Index("ix_sentiment_results_label", "label"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    model_version_id: Mapped[int] = mapped_column(ForeignKey("model_versions.id", ondelete="RESTRICT"))
    # Raw classifier output (observed from the model, not a price forecast).
    label: Mapped[SentimentLabel] = mapped_column(enum_column(SentimentLabel))
    confidence: Mapped[float] = mapped_column(Float)
    prob_positive: Mapped[float] = mapped_column(Float)
    prob_negative: Mapped[float] = mapped_column(Float)
    prob_neutral: Mapped[float] = mapped_column(Float)
    explanation: Mapped[str | None] = mapped_column(Text)
    # Composite scoring output (Phase 3+): -100..+100 sentiment, 0..100 impact, 0..1 confidence.
    sentiment_score: Mapped[float | None] = mapped_column(Float)
    impact_score: Mapped[float | None] = mapped_column(Float)
    confidence_score: Mapped[float | None] = mapped_column(Float)
    score_breakdown: Mapped[JSONDict | None] = mapped_column(JSON)

    article: Mapped[NewsArticle] = relationship()
    model_version: Mapped[ModelVersion] = relationship()


class EventClassification(TimestampMixin, Base):
    __tablename__ = "event_classifications"
    __table_args__ = (
        UniqueConstraint("article_id", "event_type"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        Index("ix_event_classifications_event_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[EventType] = mapped_column(enum_column(EventType))
    confidence: Mapped[float] = mapped_column(Float)
    method: Mapped[ClassificationMethod] = mapped_column(enum_column(ClassificationMethod))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    matched_keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    # What the event did, e.g. "easing" for a rate cut, "rising" for crude. Drives impact direction.
    variant: Mapped[str | None] = mapped_column(String(40))
    variant_certain: Mapped[bool] = mapped_column(Boolean, default=False)
    magnitude: Mapped[float | None] = mapped_column(Float)  # 0..1 size of the move when stated in the text
    is_hedged: Mapped[bool] = mapped_column(Boolean, default=False)  # reported as expectation, not fact
    rule_score: Mapped[float | None] = mapped_column(Float)
    ml_score: Mapped[float | None] = mapped_column(Float)
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL")
    )

    article: Mapped[NewsArticle] = relationship()


class StockImpactAssessment(TimestampMixin, Base):
    """Estimated (never observed) effect of an article on a stock or a sector."""

    __tablename__ = "stock_impact_assessments"
    __table_args__ = (
        CheckConstraint("company_id IS NOT NULL OR sector_id IS NOT NULL", name="has_target"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        Index("ix_stock_impact_assessments_company_created", "company_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    sector_id: Mapped[int | None] = mapped_column(
        ForeignKey("sectors.id", ondelete="CASCADE"), index=True
    )
    direction: Mapped[Direction] = mapped_column(enum_column(Direction))
    impact_level: Mapped[ImpactLevel] = mapped_column(enum_column(ImpactLevel))
    confidence: Mapped[float] = mapped_column(Float)
    time_horizon: Mapped[TimeHorizon] = mapped_column(enum_column(TimeHorizon))
    relevance_score: Mapped[float | None] = mapped_column(Float)
    reasoning: Mapped[str] = mapped_column(Text)
    is_estimate: Mapped[bool] = mapped_column(Boolean, default=True)
    # The event that produced this estimate, how the stock/sector is linked to it
    # ("direct": named in the news; "sector": reached through its sector), the numeric
    # severity behind impact_level, and the rule steps that led here.
    event_type: Mapped[EventType | None] = mapped_column(enum_column(EventType))
    relation: Mapped[str] = mapped_column(String(20), default="direct")
    severity_score: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[list[str]] = mapped_column(JSON, default=list)
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL")
    )

    article: Mapped[NewsArticle] = relationship()
    company: Mapped[Company | None] = relationship(lazy="selectin")
    sector: Mapped[Sector | None] = relationship(lazy="selectin")

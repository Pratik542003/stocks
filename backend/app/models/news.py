from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, JSONDict, TimestampMixin, enum_column
from app.database.types import UTCDateTime
from app.models.enums import SourceType


class NewsSource(TimestampMixin, Base):
    __tablename__ = "news_sources"
    __table_args__ = (
        CheckConstraint("credibility_score >= 0 AND credibility_score <= 1", name="credibility_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    source_type: Mapped[SourceType] = mapped_column(enum_column(SourceType))
    base_url: Mapped[str | None] = mapped_column(String(500))
    # Editorial prior in [0, 1] used by the scoring engine; configurable, not a measured fact.
    credibility_score: Mapped[float] = mapped_column(Float, default=0.5)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    requires_api_key: Mapped[bool] = mapped_column(Boolean, default=False)
    fetch_interval_minutes: Mapped[int] = mapped_column(Integer, default=30)
    license_notes: Mapped[str | None] = mapped_column(Text)
    config: Mapped[JSONDict] = mapped_column(JSON, default=dict)
    # Health of the most recent ingestion attempt, so failures are visible, not silent.
    last_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_status: Mapped[str | None] = mapped_column(String(40))
    last_error: Mapped[str | None] = mapped_column(String(500))

    articles: Mapped[list["NewsArticle"]] = relationship(back_populates="source")


class NewsArticle(TimestampMixin, Base):
    __tablename__ = "news_articles"
    __table_args__ = (Index("ix_news_articles_source_published", "source_id", "published_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("news_sources.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(String(2000))
    # SHA-256 of the canonicalised URL: exact-duplicate guard.
    url_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # SHA-256 of the normalised title: cheap cross-source duplicate lookup.
    title_hash: Mapped[str] = mapped_column(String(64), index=True)
    published_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)
    author: Mapped[str | None] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(8), default="en")
    duplicate_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_articles.id", ondelete="SET NULL"), index=True
    )
    # True for bundled offline fixtures so they can never be mistaken for real news.
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    raw_metadata: Mapped[JSONDict] = mapped_column(JSON, default=dict)
    # Set when company/sector detection has run, and with which detector version.
    entities_analyzed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    entities_model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), index=True
    )
    # Event classification and impact assessment stages (each records the version that ran).
    events_analyzed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    events_model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), index=True
    )
    impact_analyzed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    impact_model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), index=True
    )

    source: Mapped[NewsSource] = relationship(back_populates="articles")
    duplicate_of: Mapped["NewsArticle | None"] = relationship(remote_side=[id])

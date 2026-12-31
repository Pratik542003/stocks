from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, enum_column
from app.models.enums import MentionType
from app.models.market import Company, Sector
from app.models.news import NewsArticle


class ArticleCompanyMention(TimestampMixin, Base):
    """A tracked-universe company detected in an article, with the evidence that supports it."""

    __tablename__ = "article_company_mentions"
    __table_args__ = (
        UniqueConstraint("article_id", "company_id"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("relevance_score BETWEEN 0 AND 1", name="relevance_range"),
        Index("ix_article_company_mentions_company_relevance", "company_id", "relevance_score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    match_type: Mapped[MentionType] = mapped_column(enum_column(MentionType))
    matched_text: Mapped[str] = mapped_column(String(200))
    # Belief that the text really refers to this company (not a calibrated probability).
    confidence: Mapped[float] = mapped_column(Float)
    # How central the company is to the article: confidence x position x frequency.
    relevance_score: Mapped[float] = mapped_column(Float)
    mention_count: Mapped[int] = mapped_column(Integer, default=1)
    in_title: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence: Mapped[list[str]] = mapped_column(JSON, default=list)
    model_version_id: Mapped[int | None] = mapped_column(ForeignKey("model_versions.id", ondelete="SET NULL"))

    article: Mapped[NewsArticle] = relationship()
    company: Mapped[Company] = relationship(lazy="selectin")


class ArticleSectorTag(TimestampMixin, Base):
    __tablename__ = "article_sector_tags"
    __table_args__ = (
        UniqueConstraint("article_id", "sector_id"),
        CheckConstraint("score BETWEEN 0 AND 1", name="score_range"),
        Index("ix_article_sector_tags_sector_score", "sector_id", "score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), index=True)
    sector_id: Mapped[int] = mapped_column(ForeignKey("sectors.id", ondelete="CASCADE"))
    score: Mapped[float] = mapped_column(Float)
    sources: Mapped[list[str]] = mapped_column(JSON, default=list)  # company | keyword | semantic
    evidence: Mapped[list[str]] = mapped_column(JSON, default=list)
    model_version_id: Mapped[int | None] = mapped_column(ForeignKey("model_versions.id", ondelete="SET NULL"))

    article: Mapped[NewsArticle] = relationship()
    sector: Mapped[Sector] = relationship(lazy="selectin")

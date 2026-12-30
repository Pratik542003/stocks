from datetime import datetime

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

from app.database.base import Base, TimestampMixin, enum_column
from app.database.types import UTCDateTime
from app.models.enums import AlertTrigger, ImpactLevel
from app.models.market import Company, Sector


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64))

    watchlists: Mapped[list["Watchlist"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    alerts: Mapped[list["Alert"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Watchlist(TimestampMixin, Base):
    __tablename__ = "watchlists"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(500))

    user: Mapped[User] = relationship(back_populates="watchlists")
    items: Mapped[list["WatchlistItem"]] = relationship(
        back_populates="watchlist", cascade="all, delete-orphan"
    )


class WatchlistItem(TimestampMixin, Base):
    """A watchlist entry targets either one stock or one sector."""

    __tablename__ = "watchlist_items"
    __table_args__ = (
        CheckConstraint(
            "(company_id IS NOT NULL AND sector_id IS NULL) "
            "OR (company_id IS NULL AND sector_id IS NOT NULL)",
            name="exactly_one_target",
        ),
        UniqueConstraint("watchlist_id", "company_id"),
        UniqueConstraint("watchlist_id", "sector_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    watchlist_id: Mapped[int] = mapped_column(
        ForeignKey("watchlists.id", ondelete="CASCADE"), index=True
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    sector_id: Mapped[int | None] = mapped_column(
        ForeignKey("sectors.id", ondelete="CASCADE"), index=True
    )

    watchlist: Mapped[Watchlist] = relationship(back_populates="items")
    company: Mapped[Company | None] = relationship()
    sector: Mapped[Sector | None] = relationship()


class Alert(TimestampMixin, Base):
    """An alert rule: when `trigger_type` fires above the thresholds, notify via `channels`."""

    __tablename__ = "alerts"
    __table_args__ = (Index("ix_alerts_user_active", "user_id", "is_active"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    watchlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("watchlists.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    trigger_type: Mapped[AlertTrigger] = mapped_column(enum_column(AlertTrigger))
    channels: Mapped[list[str]] = mapped_column(JSON, default=list)
    min_impact_level: Mapped[ImpactLevel | None] = mapped_column(enum_column(ImpactLevel))
    min_abs_sentiment_score: Mapped[float | None] = mapped_column(Float)
    sentiment_change_threshold: Mapped[float | None] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_triggered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    notes: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User] = relationship(back_populates="alerts")
    watchlist: Mapped[Watchlist | None] = relationship()

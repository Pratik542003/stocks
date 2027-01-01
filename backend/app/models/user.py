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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, enum_column
from app.database.types import UTCDateTime
from app.models.enums import AlertTrigger, DeliveryStatus, ImpactLevel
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
        UniqueConstraint("watchlist_id", "sector_id", name="uq_watchlist_items_watchlist_sector"),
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
    # Minimum minutes between notifications from this rule (0 = no limit).
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    notes: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User] = relationship(back_populates="alerts")
    watchlist: Mapped[Watchlist | None] = relationship()
    events: Mapped[list["AlertEvent"]] = relationship(
        back_populates="alert", cascade="all, delete-orphan", passive_deletes=True
    )


class AlertEvent(TimestampMixin, Base):
    """One notification produced by an alert rule. Estimates are labelled as such in `payload`."""

    __tablename__ = "alert_events"
    __table_args__ = (
        # The same news can never notify the same rule twice, however often evaluation runs.
        UniqueConstraint("alert_id", "dedupe_key"),
        Index("ix_alert_events_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    trigger_type: Mapped[AlertTrigger] = mapped_column(enum_column(AlertTrigger))
    dedupe_key: Mapped[str] = mapped_column(String(160))
    article_id: Mapped[int | None] = mapped_column(ForeignKey("news_articles.id", ondelete="SET NULL"))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"))
    sector_id: Mapped[int | None] = mapped_column(ForeignKey("sectors.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text)
    severity: Mapped[ImpactLevel | None] = mapped_column(enum_column(ImpactLevel))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)  # type: ignore[type-arg]
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    alert: Mapped[Alert] = relationship(back_populates="events")
    deliveries: Mapped[list["AlertDelivery"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class AlertDelivery(TimestampMixin, Base):
    """What happened when an event was sent over one channel."""

    __tablename__ = "alert_deliveries"
    __table_args__ = (
        UniqueConstraint("event_id", "channel"),
        Index("ix_alert_deliveries_status_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("alert_events.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    status: Mapped[DeliveryStatus] = mapped_column(enum_column(DeliveryStatus))
    detail: Mapped[str | None] = mapped_column(String(300))
    attempts: Mapped[int] = mapped_column(Integer, default=1)

    event: Mapped[AlertEvent] = relationship(back_populates="deliveries")

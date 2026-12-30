from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import FINANCIAL_DISCLAIMER
from app.database.base import Base, JSONDict, TimestampMixin, enum_column
from app.database.types import UTCDateTime
from app.models.enums import BacktestStatus, EventType, SentimentLabel


class BacktestResult(TimestampMixin, Base):
    """One aggregated measurement of how stocks moved after news. Association, not causation."""

    __tablename__ = "backtest_results"
    __table_args__ = (
        CheckConstraint(
            "directional_accuracy IS NULL OR directional_accuracy BETWEEN 0 AND 1",
            name="accuracy_range",
        ),
        CheckConstraint(
            "false_positive_rate IS NULL OR false_positive_rate BETWEEN 0 AND 1",
            name="fpr_range",
        ),
        Index("ix_backtest_results_run_horizon", "run_id", "horizon"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), index=True)  # UUID grouping rows of one run
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[BacktestStatus] = mapped_column(
        enum_column(BacktestStatus), default=BacktestStatus.PENDING
    )
    horizon: Mapped[str] = mapped_column(String(20))  # 15m, 1h, 1d, 3d, 5d, 20d
    event_type: Mapped[EventType | None] = mapped_column(enum_column(EventType))
    sentiment_label: Mapped[SentimentLabel | None] = mapped_column(enum_column(SentimentLabel))
    params: Mapped[JSONDict] = mapped_column(JSON, default=dict)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    avg_return: Mapped[float | None] = mapped_column(Float)
    avg_benchmark_return: Mapped[float | None] = mapped_column(Float)
    avg_abnormal_return: Mapped[float | None] = mapped_column(Float)
    directional_accuracy: Mapped[float | None] = mapped_column(Float)
    false_positive_rate: Mapped[float | None] = mapped_column(Float)
    metrics: Mapped[JSONDict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    disclaimer: Mapped[str] = mapped_column(Text, default=FINANCIAL_DISCLAIMER)

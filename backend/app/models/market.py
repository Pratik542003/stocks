from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, enum_column
from app.database.types import UTCDateTime
from app.models.enums import AliasType, PriceInterval

# BIGINT primary keys do not autoincrement on SQLite unless they are plain INTEGER there.
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class Sector(TimestampMixin, Base):
    __tablename__ = "sectors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str | None] = mapped_column(String(500))
    # Provider symbol of a representative sector index (e.g. Yahoo Finance style), if one exists.
    index_symbol: Mapped[str | None] = mapped_column(String(40))

    companies: Mapped[list["Company"]] = relationship(back_populates="sector")


class Company(TimestampMixin, Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticker: Mapped[str] = mapped_column(String(30), unique=True)  # NSE symbol
    name: Mapped[str] = mapped_column(String(200))
    bse_code: Mapped[str | None] = mapped_column(String(12), unique=True)
    isin: Mapped[str | None] = mapped_column(String(12), unique=True)
    nse_industry: Mapped[str | None] = mapped_column(String(80))
    # Tracked universe: NIFTY 50 + NIFTY Bank + SENSEX. A company is one row however many it is in.
    in_nifty50: Mapped[bool] = mapped_column(Boolean, default=False)
    in_niftybank: Mapped[bool] = mapped_column(Boolean, default=False)
    in_sensex: Mapped[bool] = mapped_column(Boolean, default=False)
    provider_symbol: Mapped[str | None] = mapped_column(String(40))  # e.g. "RELIANCE.NS"
    sector_id: Mapped[int | None] = mapped_column(
        ForeignKey("sectors.id", ondelete="SET NULL"), index=True
    )
    parent_company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    sector: Mapped[Sector | None] = relationship(back_populates="companies", lazy="selectin")
    parent: Mapped["Company | None"] = relationship(
        remote_side=[id], back_populates="subsidiaries"
    )
    subsidiaries: Mapped[list["Company"]] = relationship(back_populates="parent")
    aliases: Mapped[list["CompanyAlias"]] = relationship(
        back_populates="company", cascade="all, delete-orphan", lazy="selectin"
    )


class CompanyAlias(TimestampMixin, Base):
    __tablename__ = "company_aliases"
    __table_args__ = (UniqueConstraint("company_id", "normalized_alias"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    alias: Mapped[str] = mapped_column(String(200))
    # Lower-cased, punctuation-stripped form used for matching.
    normalized_alias: Mapped[str] = mapped_column(String(200), index=True)
    alias_type: Mapped[AliasType] = mapped_column(enum_column(AliasType), default=AliasType.NAME)
    # Short or generic aliases that need extra context before being trusted (e.g. "LT", "SBI").
    is_ambiguous: Mapped[bool] = mapped_column(Boolean, default=False)

    company: Mapped[Company] = relationship(back_populates="aliases")


class MarketIndex(TimestampMixin, Base):
    __tablename__ = "market_indices"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(40), unique=True)  # canonical, e.g. "NIFTY50"
    name: Mapped[str] = mapped_column(String(120))
    provider_symbol: Mapped[str | None] = mapped_column(String(40))
    sector_id: Mapped[int | None] = mapped_column(
        ForeignKey("sectors.id", ondelete="SET NULL"), index=True
    )
    is_benchmark: Mapped[bool] = mapped_column(Boolean, default=False)

    prices: Mapped[list["IndexPrice"]] = relationship(back_populates="index")
    sector: Mapped[Sector | None] = relationship()


class _PriceColumns:
    """OHLCV columns shared by stock and index price tables."""

    ts: Mapped[datetime] = mapped_column(UTCDateTime)
    interval: Mapped[PriceInterval] = mapped_column(enum_column(PriceInterval))
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    adj_close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    pct_change: Mapped[float | None] = mapped_column(Float)
    provider: Mapped[str] = mapped_column(String(40))
    # Flags data the provider labels (or we know to be) delayed; never silently treated as live.
    is_delayed: Mapped[bool] = mapped_column(Boolean, default=True)
    # False while the bar's period is still running (or the provider may still revise it).
    # Partial bars are hidden from the API by default and must never feed a backtest.
    is_final: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class StockPrice(_PriceColumns, Base):
    __tablename__ = "stock_prices"
    __table_args__ = (
        UniqueConstraint("company_id", "ts", "interval", "provider"),
        Index("ix_stock_prices_company_interval_ts", "company_id", "interval", "ts"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))

    company: Mapped[Company] = relationship()


class IndexPrice(_PriceColumns, Base):
    __tablename__ = "index_prices"
    __table_args__ = (
        UniqueConstraint("index_id", "ts", "interval", "provider"),
        Index("ix_index_prices_index_interval_ts", "index_id", "interval", "ts"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True)
    index_id: Mapped[int] = mapped_column(ForeignKey("market_indices.id", ondelete="CASCADE"))

    index: Mapped[MarketIndex] = relationship(back_populates="prices")

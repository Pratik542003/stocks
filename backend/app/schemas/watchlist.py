from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.schemas.common import APIModel, UTCDatetime
from app.schemas.entities import SentimentTimeline


class WatchlistItemRead(APIModel):
    id: int
    kind: Literal["stock", "sector"]
    ticker: str | None = Field(None, description="NSE ticker for stock items")
    name: str
    sector: str | None = Field(None, description="Sector slug (the item itself for sector items)")
    created_at: UTCDatetime


class WatchlistRead(APIModel):
    id: int
    name: str
    description: str | None
    items: list[WatchlistItemRead]
    created_at: UTCDatetime


class WatchlistInput(APIModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class WatchlistCreate(WatchlistInput):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    tickers: list[Annotated[str, StringConstraints(min_length=1, max_length=30)]] = Field(
        default_factory=list, max_length=100, description="NSE tickers, e.g. TCS"
    )
    sectors: list[Annotated[str, StringConstraints(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=30, description="Sector slugs, e.g. banking"
    )

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("name must not be blank")
        return value


class WatchlistUpdate(WatchlistInput):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)


class WatchlistItemCreate(WatchlistInput):
    ticker: str | None = Field(None, min_length=1, max_length=30)
    sector: str | None = Field(None, min_length=1, max_length=80, description="Sector slug or name")

    @model_validator(mode="after")
    def _exactly_one(self) -> "WatchlistItemCreate":
        if bool(self.ticker) == bool(self.sector):
            raise ValueError("provide exactly one of `ticker` or `sector`")
        return self


class WatchedSentiment(APIModel):
    kind: Literal["stock", "sector"]
    subject: str
    timeline: SentimentTimeline
    recent_avg_score: float | None = Field(
        None, description="Relevance-weighted score over the recent window"
    )
    recent_articles: int
    baseline_avg_score: float | None = Field(
        None, description="Score over the period before the recent window"
    )
    baseline_articles: int
    change: float | None = Field(
        None, description="recent - baseline; null when either side has too few articles"
    )
    flagged: bool = Field(description="True when |change| reaches `threshold`")


class WatchlistSentiment(APIModel):
    watchlist_id: int
    days: int
    recent_window_hours: int
    baseline_days: int
    include_sample: bool
    threshold: float
    items: list[WatchedSentiment]
    note: str = (
        "News sentiment is the model-estimated tone of coverage, not a price signal. A change is only "
        "reported when both the recent window and the baseline have enough articles."
    )

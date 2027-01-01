from typing import Any

from pydantic import ConfigDict, Field, model_validator

from app.models.enums import AlertChannel, AlertTrigger, DeliveryStatus, ImpactLevel
from app.schemas.common import APIModel, UTCDatetime

TRIGGER_HELP = (
    "`high_impact_news`: an impact estimate at or above `min_impact_level` (default High). "
    "`watchlist_news`: news mentioning a watchlist stock or sector (needs `watchlist_id`). "
    "`sentiment_change`: news sentiment for a watchlist item moved by at least `sentiment_change_threshold` "
    "points versus its recent baseline (needs `watchlist_id`). "
    "`regulatory_announcement`: RBI/SEBI items or classified regulatory actions. "
    "`earnings_announcement`: results/earnings news naming a tracked company. "
    "`global_event`: Fed, global-economy, geopolitical or crude-oil events with a sector impact estimate "
    "at or above `min_impact_level` (default Moderate). "
    "With a `watchlist_id`, rules only fire for news touching that watchlist."
)


class AlertInput(APIModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class AlertCreate(AlertInput):
    name: str = Field(min_length=1, max_length=120)
    trigger_type: AlertTrigger = Field(description=TRIGGER_HELP)
    channels: list[AlertChannel] = Field(
        min_length=1, description="Where to notify. `websocket` needs a connected client"
    )
    watchlist_id: int | None = None
    min_impact_level: ImpactLevel | None = Field(
        None,
        description="Lowest estimated impact that fires the rule; trigger-specific default when omitted",
    )
    min_abs_sentiment_score: float | None = Field(
        None,
        ge=0,
        le=100,
        description="Absolute article score, or absolute recent mean for sentiment_change (0-100)",
    )
    sentiment_change_threshold: float | None = Field(
        None,
        gt=0,
        le=200,
        description="Points of change (on -100..+100) for `sentiment_change`; default 25",
    )
    cooldown_minutes: int = Field(
        0, ge=0, le=10080, description="Minimum minutes between notifications from this rule"
    )
    is_active: bool = True
    notes: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> "AlertCreate":
        needs_watchlist = {AlertTrigger.WATCHLIST_NEWS, AlertTrigger.SENTIMENT_CHANGE}
        if self.trigger_type in needs_watchlist and self.watchlist_id is None:
            raise ValueError(f"`{self.trigger_type.value}` needs a `watchlist_id`")
        if self.trigger_type == AlertTrigger.SENTIMENT_CHANGE and self.min_impact_level is not None:
            raise ValueError("`min_impact_level` does not apply to `sentiment_change`")
        if (
            self.trigger_type != AlertTrigger.SENTIMENT_CHANGE
            and self.sentiment_change_threshold is not None
        ):
            raise ValueError("`sentiment_change_threshold` only applies to `sentiment_change`")
        return self


class AlertUpdate(AlertInput):
    name: str | None = Field(None, min_length=1, max_length=120)
    channels: list[AlertChannel] | None = Field(None, min_length=1)
    min_impact_level: ImpactLevel | None = None
    min_abs_sentiment_score: float | None = Field(None, ge=0, le=100)
    sentiment_change_threshold: float | None = Field(None, gt=0, le=200)
    cooldown_minutes: int | None = Field(None, ge=0, le=10080)
    is_active: bool | None = None
    notes: str | None = Field(None, max_length=1000)


class AlertRead(APIModel):
    id: int
    name: str
    trigger_type: AlertTrigger
    channels: list[AlertChannel]
    watchlist_id: int | None
    min_impact_level: ImpactLevel | None
    min_abs_sentiment_score: float | None
    sentiment_change_threshold: float | None
    cooldown_minutes: int
    is_active: bool
    last_triggered_at: UTCDatetime | None
    notes: str | None
    created_at: UTCDatetime


class DeliveryRead(APIModel):
    channel: str
    status: DeliveryStatus
    detail: str | None
    attempts: int


class AlertEventRead(APIModel):
    id: int
    alert_id: int
    alert_name: str
    trigger_type: AlertTrigger
    title: str
    message: str
    severity: ImpactLevel | None = Field(None, description="Estimated impact (a model estimate)")
    article_id: int | None
    payload: dict[str, Any]
    created_at: UTCDatetime
    read_at: UTCDatetime | None
    suppressed: bool = Field(
        False, description="Recorded without sending due to cooldown or per-run limit"
    )
    deliveries: list[DeliveryRead]


class TestNotificationRequest(AlertInput):
    __test__ = False  # not a pytest class

    channels: list[AlertChannel] = Field(min_length=1)


class TestNotificationResult(APIModel):
    __test__ = False

    results: list[DeliveryRead]


class AlertRunResult(APIModel):
    rules: int
    articles_considered: int
    events_created: int
    events_suppressed: int
    deliveries: dict[str, int]
    news_broadcast: int


class ReadAllResult(APIModel):
    marked_read: int

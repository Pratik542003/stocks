from typing import Any, Literal

from pydantic import AwareDatetime, Field

from app.models.backtest import BACKTEST_DISCLAIMER
from app.models.enums import BacktestStatus, EventType, ImpactLevel
from app.schemas.common import APIModel, UTCDatetime

Horizon = Literal["15m", "1h", "1d", "3d", "5d", "20d"]


class BacktestRunRequest(APIModel):
    horizons: list[Horizon] = Field(
        default_factory=lambda: ["15m", "1h", "1d", "3d", "5d", "20d"],
        description="15m and 1h need stored intraday bars (Yahoo keeps about 60 days); day horizons are "
        "trading sessions. Windows whose prices are not yet available are skipped, never estimated",
    )
    benchmark: Literal["NIFTY50", "SENSEX", "BANKNIFTY"] = "NIFTY50"
    target: Literal["stock", "sector"] = Field(
        "stock", description="`sector` validates sector estimates against the sector index (where one exists)"
    )
    relation: Literal["direct", "sector"] | None = Field(
        None, description="Only estimates where the stock is named (`direct`) or reached via its sector"
    )
    event_types: list[EventType] | None = None
    since: AwareDatetime | None = Field(None, description="Only articles published at or after this UTC time")
    until: AwareDatetime | None = None
    include_sample: bool = Field(False, description="Include bundled [SAMPLE] fixtures (synthetic news)")
    allow_synthetic: bool = Field(
        False, description="Allow synthetic `sample` prices; for exercising the pipeline only"
    )
    latency_minutes: int = Field(0, ge=0, le=1440, description="Delay between publication and acting on it")
    reaction_base: Literal["open", "previous_close"] = Field(
        "open",
        description="For news published while the market was closed: measure from the next opening price "
        "(`open`, what could actually be traded) or from the last close before the news "
        "(`previous_close`, includes the overnight gap)",
    )
    sigma_multiple: float = Field(1.0, gt=0, le=5, description="A move is 'meaningful' beyond this many typical moves")
    flag_min_level: ImpactLevel = Field(ImpactLevel.MODERATE, description="Lowest impact level counted as a 'flag'")
    min_sample: int = Field(30, ge=1, description="News days needed before a result is called `sufficient`")
    wait: bool = Field(False, description="Run synchronously and return the finished run (small datasets)")


class BacktestRunRead(APIModel):
    id: str
    status: BacktestStatus
    params: dict[str, Any]
    summary: dict[str, Any] = Field(
        description="Counts, skip reasons per horizon, price provider, benchmark, data range, worked examples"
    )
    error_message: str | None
    created_at: UTCDatetime
    started_at: UTCDatetime | None
    completed_at: UTCDatetime | None
    disclaimer: str = BACKTEST_DISCLAIMER


class BacktestResultRead(APIModel):
    horizon: str
    group_type: Literal["overall", "event_type", "sentiment", "direction", "impact_level", "relation", "entry_basis"]
    group_value: str | None
    sample_size: int = Field(description="Number of (article, target) observations")
    avg_return: float | None = Field(None, description="Mean return in percent")
    avg_benchmark_return: float | None
    avg_abnormal_return: float | None = Field(None, description="Mean of (return - benchmark return), percent")
    directional_accuracy: float | None = Field(
        None, description="Share of news days on which the expected direction matched the abnormal return's sign (0..1)"
    )
    false_positive_rate: float | None = Field(
        None, description="Share of flagged directional calls with no meaningful move in the predicted direction; "
        "compare with `metrics.chance_false_positive_rate`, the rate a coin-flip direction would give"
    )
    metrics: dict[str, Any] = Field(
        description="Medians, 95% interval and p-value for accuracy, outcome breakdown, reliability"
    )


class BacktestResults(APIModel):
    run: BacktestRunRead | None
    results: list[BacktestResultRead]
    notes: list[str]

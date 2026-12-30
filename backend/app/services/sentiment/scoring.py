import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.timeutils import to_utc_iso

RELIABILITY_FACTORS = ("source_credibility", "novelty", "company_relevance")
IMPACT_FACTORS = (
    "sentiment_strength",
    "source_credibility",
    "recency",
    "coverage",
    "event_importance",
    "company_relevance",
    "historical_reaction",
)


class ScoreConfig(BaseModel):
    """Tunable scoring parameters. Weights need not sum to 1: only factors that are actually
    available are used, and their weights are renormalised."""

    model_config = ConfigDict(extra="forbid")

    # How much to trust the sentiment direction (dampens the -100..+100 score).
    reliability_weights: dict[str, float] = {
        "source_credibility": 0.5,
        "novelty": 0.3,
        "company_relevance": 0.2,  # available from Phase 4
    }
    # What makes news potentially market-moving (0..100 impact score).
    impact_weights: dict[str, float] = {
        "sentiment_strength": 0.25,
        "source_credibility": 0.15,
        "recency": 0.15,
        "coverage": 0.10,
        "event_importance": 0.20,  # Phase 5
        "company_relevance": 0.10,  # Phase 4
        "historical_reaction": 0.05,  # Phase 7
    }
    recency_half_life_hours: float = Field(24.0, gt=0)
    coverage_cap: int = Field(5, ge=1)  # this many repeat reports already counts as "full" coverage
    duplicate_novelty: float = Field(0.3, ge=0, le=1)  # novelty of an article repeating a story
    confidence_floor: float = Field(0.6, ge=0, le=1)

    @field_validator("reliability_weights", "impact_weights")
    @classmethod
    def _check_weights(cls, weights: dict[str, float], info) -> dict[str, float]:  # type: ignore[no-untyped-def]
        allowed = RELIABILITY_FACTORS if info.field_name == "reliability_weights" else IMPACT_FACTORS
        unknown = set(weights) - set(allowed)
        if unknown:
            raise ValueError(f"unknown factors {sorted(unknown)}; allowed: {list(allowed)}")
        if any(w < 0 or not math.isfinite(w) for w in weights.values()):
            raise ValueError("weights must be finite and non-negative")
        if sum(weights.values()) <= 0:
            raise ValueError("at least one weight must be positive")
        return weights

    @classmethod
    def from_overrides(cls, overrides: dict[str, Any] | None) -> "ScoreConfig":
        """Defaults with `overrides` applied; weight dicts are merged key by key."""
        defaults = cls()
        data = dict(overrides or {})
        for key in ("reliability_weights", "impact_weights"):
            data[key] = {**getattr(defaults, key), **data.get(key, {})}
        return cls(**data)


@dataclass(frozen=True)
class ScoreInputs:
    prob_positive: float
    prob_negative: float
    model_confidence: float
    source_credibility: float
    published_at: datetime
    now: datetime
    is_duplicate: bool = False
    duplicate_count: int = 0  # how many later articles repeat this story
    # Not yet available in this phase; None means "unknown", never a guessed value.
    company_relevance: float | None = None
    event_importance: float | None = None
    historical_reaction: float | None = None


@dataclass(frozen=True)
class ScoreResult:
    sentiment_score: float  # -100..+100
    impact_score: float  # 0..100
    confidence_score: float  # 0..1
    breakdown: dict[str, Any] = field(default_factory=dict)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _weighted_mean(
    values: dict[str, float | None], weights: dict[str, float]
) -> tuple[float | None, dict[str, dict[str, Any]], float]:
    """Weighted mean over available factors -> (mean, per-factor detail, completeness 0..1)."""
    configured = {k: w for k, w in weights.items() if w > 0}
    available = {k: w for k, w in configured.items() if values.get(k) is not None}
    total_configured = sum(configured.values())
    total_available = sum(available.values())
    detail: dict[str, dict[str, Any]] = {}
    for key, weight in configured.items():
        if key in available:
            detail[key] = {
                "value": round(values[key], 4),  # type: ignore[arg-type]
                "weight": round(weight / total_available, 4),
                "available": True,
            }
        else:
            detail[key] = {"value": None, "weight": 0.0, "available": False,
                           "configured_weight": weight}  # fmt: skip
    if not available:
        return None, detail, 0.0
    mean = sum(values[k] * w for k, w in available.items()) / total_available  # type: ignore[operator]
    return mean, detail, total_available / total_configured


def compute_score(inputs: ScoreInputs, config: ScoreConfig) -> ScoreResult:
    polarity = inputs.prob_positive - inputs.prob_negative
    age_hours = max((inputs.now - inputs.published_at).total_seconds() / 3600, 0.0)
    factors: dict[str, float | None] = {
        "sentiment_strength": abs(polarity),
        "source_credibility": _clamp(inputs.source_credibility, 0, 1),
        "recency": 0.5 ** (age_hours / config.recency_half_life_hours),
        "novelty": config.duplicate_novelty if inputs.is_duplicate else 1.0,
        "coverage": min(
            math.log1p(max(inputs.duplicate_count, 0)) / math.log1p(config.coverage_cap), 1.0
        ),
        "company_relevance": inputs.company_relevance,
        "event_importance": inputs.event_importance,
        "historical_reaction": inputs.historical_reaction,
    }

    reliability, reliability_detail, _ = _weighted_mean(factors, config.reliability_weights)
    impact, impact_detail, completeness = _weighted_mean(factors, config.impact_weights)
    reliability_value = 1.0 if reliability is None else reliability

    sentiment_score = round(_clamp(100 * polarity * reliability_value, -100, 100), 1)
    impact_score = round(_clamp(100 * (impact or 0.0), 0, 100), 1)
    confidence_score = round(
        _clamp(
            inputs.model_confidence
            * (config.confidence_floor + (1 - config.confidence_floor) * completeness),
            0,
            1,
        ),
        3,
    )
    unavailable = sorted(
        k for k in IMPACT_FACTORS if k in config.impact_weights and factors.get(k) is None
        and config.impact_weights[k] > 0
    )  # fmt: skip
    breakdown = {
        "polarity": round(polarity, 4),
        "model_confidence": round(inputs.model_confidence, 4),
        "reliability": {"value": round(reliability_value, 4), "factors": reliability_detail},
        "impact": {"value": round(impact or 0.0, 4), "factors": impact_detail},
        "analysis_completeness": round(completeness, 4),
        "unavailable_factors": unavailable,
        "age_hours": round(age_hours, 2),
        "scored_at": to_utc_iso(inputs.now),
        "formulas": {
            "sentiment_score": "100 x (P(positive) - P(negative)) x reliability",
            "impact_score": "100 x weighted mean of available impact factors",
            "confidence_score": "model confidence x (floor + (1 - floor) x analysis completeness)",
        },
    }
    return ScoreResult(sentiment_score, impact_score, confidence_score, breakdown)

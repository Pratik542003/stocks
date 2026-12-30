from typing import Annotated, Any

from pydantic import Field, StringConstraints, model_validator

from app.models.analysis import ModelVersion, SentimentResult
from app.models.enums import SentimentLabel
from app.schemas.common import APIModel, UTCDatetime

SENTIMENT_NOTE = (
    "Sentiment is the tone of the text as judged by a model. It is not a forecast of "
    "price movement and not investment advice."
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Probabilities(APIModel):
    positive: float
    negative: float
    neutral: float


class SentimentSummary(APIModel):
    label: SentimentLabel
    confidence: float = Field(description="Model probability for `label`; not a calibrated accuracy")
    probabilities: Probabilities
    sentiment_score: float | None = Field(None, description="-100..+100")
    impact_score: float | None = Field(None, description="0..100")
    confidence_score: float | None = Field(None, description="0..1, includes analysis completeness")
    explanation: str | None
    model_name: str
    model_version: str
    analyzed_at: UTCDatetime

    @classmethod
    def from_rows(cls, result: SentimentResult, mv: ModelVersion) -> "SentimentSummary":
        return cls(
            label=result.label,
            confidence=result.confidence,
            probabilities=Probabilities(
                positive=result.prob_positive,
                negative=result.prob_negative,
                neutral=result.prob_neutral,
            ),
            sentiment_score=result.sentiment_score,
            impact_score=result.impact_score,
            confidence_score=result.confidence_score,
            explanation=result.explanation,
            model_name=mv.name,
            model_version=mv.version,
            analyzed_at=result.created_at,
        )


class SentimentDetail(SentimentSummary):
    score_breakdown: dict[str, Any] | None = None

    @classmethod
    def from_rows(cls, result: SentimentResult, mv: ModelVersion) -> "SentimentDetail":
        base = SentimentSummary.from_rows(result, mv)
        return cls(**base.model_dump(), score_breakdown=result.score_breakdown)


class AnalyzeRequest(APIModel):
    texts: list[Text] = Field(min_length=1, max_length=32)
    explain: bool = Field(
        False, description="Add per-word influence via occlusion (slower; at most 5 texts)"
    )

    @model_validator(mode="after")
    def _limit_explain(self) -> "AnalyzeRequest":
        if self.explain and len(self.texts) > 5:
            raise ValueError("explain=true supports at most 5 texts per request")
        return self


class WordImpactRead(APIModel):
    word: str
    impact: float = Field(description="Drop in the predicted class probability if the word is removed")


class AnalyzeItem(APIModel):
    text: str
    label: SentimentLabel
    confidence: float
    probabilities: Probabilities
    margin: float = Field(description="Gap between the two most likely classes; small means uncertain")
    explanation: str
    top_words: list[WordImpactRead] | None = None


class ModelInfo(APIModel):
    name: str
    version: str
    backend: str


class AnalyzeResponse(APIModel):
    model: ModelInfo
    results: list[AnalyzeItem]
    note: str = SENTIMENT_NOTE


class RunRequest(APIModel):
    limit: int | None = Field(None, ge=1, le=2000, description="Max articles to analyse this run")


class RunResult(APIModel):
    analyzed: int
    remaining: int
    model_name: str
    model_version: str
    duration_ms: float


class ModelStatus(APIModel):
    configured_backend: str
    active_backend: str
    ml_packages_installed: bool
    model_loaded: bool
    model_name: str | None
    license_note: str | None

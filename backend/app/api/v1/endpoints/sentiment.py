from fastapi import APIRouter, Request

from app.api.deps import CurrentSuperuser, CurrentUser, DbSession, SettingsDep
from app.core.constants import FINANCIAL_DISCLAIMER  # noqa: F401
from app.ml.finbert import ml_packages_installed
from app.schemas.common import ErrorResponse
from app.schemas.sentiment import (
    AnalyzeItem,
    AnalyzeRequest,
    AnalyzeResponse,
    ModelInfo,
    ModelStatus,
    Probabilities,
    RunRequest,
    RunResult,
    WordImpactRead,
)
from app.services.sentiment.engine import DEFAULT_FINBERT, DEFAULT_FINBERT_LICENSE

router = APIRouter(prefix="/sentiment", tags=["Sentiment"])

_ERRORS = {
    401: {"model": ErrorResponse},
    503: {"model": ErrorResponse, "description": "ML backend unavailable"},
}


@router.get("/model", response_model=ModelStatus, summary="Sentiment model status")
async def model_status(request: Request, settings: SettingsDep) -> ModelStatus:
    engine = request.app.state.sentiment_engine
    name = settings.finbert_model_name if engine.backend == "finbert" else "lexicon-baseline"
    return ModelStatus(
        configured_backend=settings.sentiment_backend,
        active_backend=engine.backend,
        ml_packages_installed=ml_packages_installed(),
        model_loaded=engine.is_loaded,
        model_name=name,
        license_note=DEFAULT_FINBERT_LICENSE
        if engine.backend == "finbert" and name == DEFAULT_FINBERT
        else None,
    )


@router.post(
    "/analyze",
    response_model=AnalyzeResponse,
    summary="Classify ad-hoc text (authenticated)",
    description="Batch-classifies up to 32 texts on CPU. With `explain=true`, also returns the "
    "words that most influenced the prediction (slower, at most 5 texts). The first call may "
    "download the model weights.",
    responses=_ERRORS,
)
async def analyze(body: AnalyzeRequest, request: Request, _: CurrentUser) -> AnalyzeResponse:
    engine = request.app.state.sentiment_engine
    descriptor = await engine.describe()
    predictions = await engine.predict(body.texts, explain=body.explain)
    results = [
        AnalyzeItem(
            text=text,
            label=p.label,
            confidence=p.confidence,
            probabilities=Probabilities(
                positive=p.prob_positive, negative=p.prob_negative, neutral=p.prob_neutral
            ),
            margin=p.margin,
            explanation=p.explanation,
            top_words=[WordImpactRead(word=w.word, impact=w.impact) for w in p.top_words]
            if body.explain
            else None,
        )
        for text, p in zip(body.texts, predictions, strict=True)
    ]
    return AnalyzeResponse(
        model=ModelInfo(name=descriptor.name, version=descriptor.version, backend=descriptor.backend),
        results=results,
    )


@router.post(
    "/run",
    response_model=RunResult,
    summary="Analyse stored articles that have no sentiment yet (superuser)",
    responses={**_ERRORS, 403: {"model": ErrorResponse}},
)
async def run_analysis(
    body: RunRequest, request: Request, session: DbSession, _: CurrentSuperuser
) -> RunResult:
    stats = await request.app.state.sentiment_service.analyze_pending(session, limit=body.limit)
    return RunResult(
        analyzed=stats.analyzed,
        remaining=stats.remaining,
        model_name=stats.model_name,
        model_version=stats.model_version,
        duration_ms=stats.duration_ms,
    )

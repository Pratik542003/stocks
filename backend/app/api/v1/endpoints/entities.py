from fastapi import APIRouter, Request

from app.api.deps import CurrentSuperuser, CurrentUser, DbSession
from app.schemas.common import ErrorResponse
from app.schemas.entities import (
    AnalyzeEntitiesRequest,
    AnalyzeEntitiesResponse,
    EntityRunRequest,
    EntityRunResult,
    RejectedCandidateRead,
)
from app.schemas.entity_base import DetectedCompany, DetectedSector
from app.services.entity_detection.normalize import slugify

router = APIRouter(prefix="/entities", tags=["Entities"])

_ERRORS = {401: {"model": ErrorResponse}, 503: {"model": ErrorResponse, "description": "Optional model unavailable"}}


@router.post(
    "/analyze",
    response_model=AnalyzeEntitiesResponse,
    summary="Detect tracked companies and sectors in ad-hoc text (authenticated)",
    description="Returns accepted companies and sectors with evidence, plus the candidates that "
    "were rejected as likely false positives and why (e.g. `Lt Governor` is not `LT`).",
    responses=_ERRORS,
)
async def analyze_entities(
    body: AnalyzeEntitiesRequest, request: Request, session: DbSession, _: CurrentUser
) -> AnalyzeEntitiesResponse:
    result, detector = await request.app.state.entity_service.detect_text(session, body.title, body.summary)
    info = detector.index.companies
    return AnalyzeEntitiesResponse(
        detector_version=detector.version,
        companies=[
            DetectedCompany(
                ticker=m.ticker, name=info[m.company_id].name, sector=info[m.company_id].sector,
                match_type=m.match_type, matched_text=m.matched_text, confidence=m.confidence,
                relevance=m.relevance, mention_count=m.count, in_title=m.in_title, evidence=m.evidence,
            )
            for m in result.companies
        ],
        sectors=[
            DetectedSector(name=t.sector, slug=slugify(t.sector), score=t.score, sources=t.sources,
                           evidence=t.evidence)
            for t in result.sectors
        ],
        rejected=[RejectedCandidateRead(ticker=r.ticker, text=r.text, reason=r.reason) for r in result.rejected],
    )  # fmt: skip


@router.post(
    "/run",
    response_model=EntityRunResult,
    summary="Detect entities in stored articles not yet analysed by the current detector (superuser)",
    responses={**_ERRORS, 403: {"model": ErrorResponse}},
)
async def run_entities(
    body: EntityRunRequest, request: Request, session: DbSession, _: CurrentSuperuser
) -> EntityRunResult:
    stats = await request.app.state.entity_service.analyze_pending(session, limit=body.limit)
    return EntityRunResult(
        analyzed=stats.analyzed, remaining=stats.remaining, companies_found=stats.companies_found,
        articles_with_companies=stats.articles_with_companies, detector_version=stats.detector_version,
        duration_ms=stats.duration_ms,
    )  # fmt: skip

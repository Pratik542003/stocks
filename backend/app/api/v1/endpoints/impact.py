from fastapi import APIRouter, Request

from app.api.deps import CurrentSuperuser, CurrentUser, DbSession
from app.api.v1.impact_serializers import adhoc_impact, event_summary_from_finding
from app.schemas.common import ErrorResponse
from app.schemas.impact import (
    AnalyzeImpactRequest,
    ImpactAnalysisRead,
    ImpactRunRequest,
    ImpactRunResult,
    RuleEffect,
    RuleSet,
)
from app.services.impact.rules import COMPANY_EFFECTS, SECTOR_EFFECTS

router = APIRouter(prefix="/impact", tags=["Impact"])

_ERRORS = {401: {"model": ErrorResponse}, 503: {"model": ErrorResponse, "description": "Optional model unavailable"}}


@router.post(
    "/analyze",
    response_model=ImpactAnalysisRead,
    summary="Estimate the market impact of a headline (authenticated)",
    description="Classifies the event, detects tracked companies and sectors, reads the tone, and returns "
    "the estimated effect. The result is illustrative: a rule-based expectation, not a forecast. "
    "Nothing is stored.",
    responses=_ERRORS,
)
async def analyze_impact(
    body: AnalyzeImpactRequest, request: Request, session: DbSession, _: CurrentUser
) -> ImpactAnalysisRead:
    events, _, analysis, tone = await request.app.state.impact_service.analyze_text(
        session, body.title, body.summary, body.source, body.source_credibility
    )
    primary = next((e for e in events if e.is_primary), None)
    return adhoc_impact(body.title, analysis, event_summary_from_finding(primary) if primary else None, tone)


@router.post(
    "/run",
    response_model=ImpactRunResult,
    summary="Classify events and assess impact for stored articles (superuser)",
    responses={**_ERRORS, 403: {"model": ErrorResponse}},
)
async def run_impact(
    body: ImpactRunRequest, request: Request, session: DbSession, _: CurrentSuperuser
) -> ImpactRunResult:
    events = await request.app.state.event_service.analyze_pending(session, limit=body.limit)
    impact = await request.app.state.impact_service.analyze_pending(session, limit=body.limit, redo=body.redo)
    return ImpactRunResult(
        events_analyzed=events.analyzed, events_remaining=events.remaining, articles_with_event=events.with_event,
        impact_analyzed=impact.analyzed, impact_remaining=impact.remaining, assessments=impact.assessments,
        classifier_version=events.classifier_version, engine_version=impact.engine_version,
        duration_ms=round(events.duration_ms + impact.duration_ms, 1),
    )  # fmt: skip


@router.get(
    "/rules",
    response_model=list[RuleSet],
    summary="The editable event-to-sector rules behind the estimates",
    description="Transparency endpoint. These are textbook relationships with plain-language "
    "rationales; edit `app/services/impact/rules.py` to change them.",
)
async def rules() -> list[RuleSet]:
    out: list[RuleSet] = []
    for (event, variant), effects in SECTOR_EFFECTS.items():
        overrides = COMPANY_EFFECTS.get((event, variant), {})
        out.append(
            RuleSet(
                event_type=event, variant=variant,
                sector_effects=[RuleEffect(sector=e.sector, direction=e.direction, strength=e.strength,
                                           rationale=e.rationale, only=list(e.only)) for e in effects],
                company_overrides={t: RuleEffect(sector="", direction=o.direction, strength=o.strength, rationale=o.rationale)
                                   for t, o in overrides.items()},
            )
        )  # fmt: skip
    return out

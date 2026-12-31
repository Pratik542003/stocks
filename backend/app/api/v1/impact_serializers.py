from collections.abc import Sequence

from app.models.analysis import EventClassification, StockImpactAssessment
from app.models.enums import Direction, ImpactLevel, SentimentLabel
from app.schemas.impact import AffectedStock, AssessmentRead, EventSummary, ImpactAnalysisRead
from app.services.impact.engine import LEVEL_RANK, Assessment, ImpactAnalysis

MAX_AFFECTED_STOCKS = 12


def event_summary(e: EventClassification) -> EventSummary:
    return EventSummary(
        event_type=e.event_type, confidence=e.confidence, variant=e.variant, method=e.method,
        is_primary=e.is_primary, magnitude=e.magnitude, is_hedged=e.is_hedged, matched_keywords=list(e.matched_keywords or []),
    )  # fmt: skip


def event_summary_from_finding(f) -> EventSummary:  # type: ignore[no-untyped-def]
    return EventSummary(
        event_type=f.event, confidence=f.confidence, variant=f.variant, method=f.method, is_primary=f.is_primary,
        magnitude=f.magnitude, is_hedged=f.hedged, matched_keywords=list(f.matched),
    )  # fmt: skip


def stored_assessment_read(a: StockImpactAssessment, *, evidence: bool) -> AssessmentRead:
    is_stock = a.company_id is not None
    return AssessmentRead(
        target_type="stock" if is_stock else "sector",
        ticker=a.company.ticker if a.company else None,
        company_name=a.company.name if a.company else None,
        sector=a.sector.name if a.sector else None,
        direction=a.direction, impact=a.impact_level, confidence=a.confidence, time_horizon=a.time_horizon,
        relation=a.relation, event_type=a.event_type, reasoning=a.reasoning, severity_score=a.severity_score,
        relevance=a.relevance_score, is_estimate=a.is_estimate, evidence=list(a.evidence or []) if evidence else None,
    )  # fmt: skip


def engine_assessment_read(a: Assessment, *, evidence: bool) -> AssessmentRead:
    return AssessmentRead(
        target_type="stock" if a.ticker else "sector", ticker=a.ticker, company_name=a.company_name, sector=a.sector,
        direction=a.direction, impact=a.level, confidence=a.confidence, time_horizon=a.horizon, relation=a.relation,  # type: ignore[arg-type]
        event_type=a.event, reasoning=a.reasoning, severity_score=a.severity, relevance=a.relevance,
        evidence=a.evidence if evidence else None,
    )  # fmt: skip


def _compose(
    headline: str,
    reads: Sequence[AssessmentRead],
    event: EventSummary | None,
    sentiment: tuple[SentimentLabel | None, float | None],
    *,
    notes: list[str],
    tone_note: str | None,
    illustrative: bool,
) -> ImpactAnalysisRead:
    ranked = sorted(reads, key=lambda r: -(r.severity_score or 0))
    sectors = list(dict.fromkeys(r.sector for r in ranked if r.target_type == "sector" and r.sector))
    stocks: list[AffectedStock] = []
    seen: set[str] = set()
    for r in ranked:
        if r.ticker and r.ticker not in seen and len(stocks) < MAX_AFFECTED_STOCKS:
            seen.add(r.ticker)
            stocks.append(AffectedStock(ticker=r.ticker, name=r.company_name, direction=r.direction, impact=r.impact,
                                        confidence=r.confidence, relation=r.relation, reason=r.reasoning))  # fmt: skip
    overall = max((r.impact for r in ranked), key=lambda lv: LEVEL_RANK[lv], default=ImpactLevel.NEGLIGIBLE)
    top = ranked[0] if ranked else None
    return ImpactAnalysisRead(
        headline=headline, sentiment=sentiment[0], sentiment_score=sentiment[1],
        confidence=top.confidence if top else (event.confidence if event else None),
        event_type=event.event_type if event else None, event_variant=event.variant if event else None,
        impact_level=overall, affected_sectors=sectors, affected_stocks=stocks,
        time_horizon=top.time_horizon if top else None, is_illustrative=illustrative,
        assessments=list(ranked), notes=notes, tone_note=tone_note,
    )  # fmt: skip


def tone_note(label: SentimentLabel | None, reads: Sequence[AssessmentRead]) -> str | None:
    """Explains a clash between the wording's tone and the expected effect, if there is one."""
    if label is None:
        return None
    lead = next((r for r in sorted(reads, key=lambda r: -(r.severity_score or 0)) if r.direction in (Direction.BULLISH, Direction.BEARISH)), None)
    if lead is None:
        return None
    clash = (label == SentimentLabel.NEGATIVE and lead.direction == Direction.BULLISH) or (
        label == SentimentLabel.POSITIVE and lead.direction == Direction.BEARISH
    )
    if not clash:
        return None
    return (f"The wording reads {label.value}, but the expected effect on {lead.sector or lead.ticker} is "
            f"{lead.direction.value}: {lead.reasoning} News tone and expected market effect are different things.")  # fmt: skip


def stored_impact(
    headline: str,
    events: Sequence[EventClassification],
    assessments: Sequence[StockImpactAssessment],
    sentiment: tuple[SentimentLabel | None, float | None],
) -> ImpactAnalysisRead | None:
    if not events and not assessments:
        return None
    primary = next((e for e in events if e.is_primary), events[0] if events else None)
    reads = [stored_assessment_read(a, evidence=True) for a in assessments]
    return _compose(headline, reads, event_summary(primary) if primary else None, sentiment, notes=[],
                    tone_note=tone_note(sentiment[0], reads), illustrative=False)  # fmt: skip


def adhoc_impact(
    headline: str, analysis: ImpactAnalysis, primary: EventSummary | None, sentiment: tuple[SentimentLabel | None, float | None]
) -> ImpactAnalysisRead:
    return _compose(headline, [engine_assessment_read(a, evidence=True) for a in analysis.assessments], primary,
                    sentiment, notes=analysis.notes, tone_note=analysis.tone_note, illustrative=True)  # fmt: skip

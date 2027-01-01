"""Alert rules as pure functions: given an analysed article (and a watchlist scope), does a rule fire?

Nothing here touches the database or the network, so every rule is unit-testable. Impact levels are
model ESTIMATES and tone is a reading of the wording; messages say so.
"""

from collections.abc import Sequence
from datetime import datetime

from app.core.timeutils import to_utc_iso
from app.models.enums import AlertTrigger, EventType, ImpactLevel, SentimentLabel
from app.services.impact.engine import LEVEL_RANK
from app.services.notifications.types import ArticleFacts, AssessmentFact, Hit, RuleSnapshot, Scope

REGULATOR_SOURCES = {"rbi", "sebi"}  # Indian regulators; the Fed is a global event
EARNINGS_EVENTS = {EventType.QUARTERLY_RESULTS, EventType.CORPORATE_EARNINGS}
GLOBAL_EVENTS = {
    EventType.US_FED_POLICY,
    EventType.GLOBAL_ECONOMIC,
    EventType.GEOPOLITICAL,
    EventType.CRUDE_OIL,
}
DEFAULT_MIN_LEVEL = {
    AlertTrigger.HIGH_IMPACT_NEWS.value: ImpactLevel.HIGH,
    AlertTrigger.GLOBAL_EVENT.value: ImpactLevel.MODERATE,
}
LABELS = {
    AlertTrigger.HIGH_IMPACT_NEWS.value: "High-impact news",
    AlertTrigger.REGULATORY_ANNOUNCEMENT.value: "Regulatory announcement",
    AlertTrigger.EARNINGS_ANNOUNCEMENT.value: "Earnings / results",
    AlertTrigger.GLOBAL_EVENT.value: "Global event",
    AlertTrigger.WATCHLIST_NEWS.value: "Watchlist news",
    AlertTrigger.SENTIMENT_CHANGE.value: "Sentiment change",
}
ESTIMATE_NOTE = "Impact is a model estimate, not a forecast. Not investment advice."
SCOPED_TRIGGERS = {AlertTrigger.WATCHLIST_NEWS.value, AlertTrigger.SENTIMENT_CHANGE.value}


def default_min_rank(trigger: str) -> int | None:
    level = DEFAULT_MIN_LEVEL.get(trigger)
    return LEVEL_RANK[level] if level else None


def _scoped_assessments(facts: ArticleFacts, scope: Scope | None) -> list[AssessmentFact]:
    if scope is None:
        return list(facts.assessments)
    return [
        a
        for a in facts.assessments
        if (a.company_id is not None and a.company_id in scope.company_ids)
        or (a.sector_id in scope.sector_ids and (a.company_id is None or a.relation == "direct"))
    ]


def _touched(
    facts: ArticleFacts, scope: Scope, min_company: float, min_sector: float
) -> tuple[list[int], list[int]]:
    """Apply the same mention and tag floors as the watchlist news feed."""
    companies = {
        c for c, rel in facts.companies.items() if rel >= min_company and c in scope.company_ids
    }
    sectors = {
        s for s, score in facts.sectors.items() if score >= min_sector and s in scope.sector_ids
    }
    return sorted(companies), sorted(sectors)


def _passes_sentiment(rule: RuleSnapshot, facts: ArticleFacts) -> bool:
    if rule.min_abs_sentiment is None:
        return True
    return (
        facts.sentiment_score is not None and abs(facts.sentiment_score) >= rule.min_abs_sentiment
    )


def evaluate_article(
    rule: RuleSnapshot,
    facts: ArticleFacts,
    scope: Scope | None,
    *,
    min_company: float,
    min_sector: float,
) -> Hit | None:
    """Does `rule` fire for this article? Returns the notification content, or None."""
    trigger = rule.trigger
    if trigger == AlertTrigger.SENTIMENT_CHANGE.value:
        return None  # evaluated over a time window, see `sentiment_shift`
    if (trigger in SCOPED_TRIGGERS or rule.watchlist_id is not None) and scope is None:
        return None
    if not _passes_sentiment(rule, facts):
        return None

    company_ids: list[int] = []
    sector_ids: list[int] = []
    min_rank = rule.min_rank if rule.min_rank is not None else default_min_rank(trigger)
    hits = [a for a in _scoped_assessments(facts, scope) if min_rank is None or a.rank >= min_rank]
    if min_rank is not None and not hits:
        return None
    severity = max(hits, key=lambda a: a.rank).level if hits else None
    if trigger in {AlertTrigger.HIGH_IMPACT_NEWS.value, AlertTrigger.GLOBAL_EVENT.value}:
        if trigger == AlertTrigger.GLOBAL_EVENT.value and facts.primary_event not in GLOBAL_EVENTS:
            return None
        company_ids = list(dict.fromkeys(a.company_id for a in hits if a.company_id is not None))
        sector_ids = list(
            dict.fromkeys(
                a.sector_id for a in hits if a.company_id is None and a.sector_id is not None
            )
        )
    elif trigger == AlertTrigger.WATCHLIST_NEWS.value:
        assert scope is not None
        company_ids, sector_ids = _touched(facts, scope, min_company, min_sector)
        if not company_ids and not sector_ids:
            return None
    elif trigger == AlertTrigger.REGULATORY_ANNOUNCEMENT.value:
        if (
            facts.source_slug not in REGULATOR_SOURCES
            and facts.primary_event != EventType.REGULATORY_ACTION
        ):
            return None
        if scope is not None:
            company_ids, sector_ids = _touched(facts, scope, min_company, min_sector)
            sector_ids = sorted(
                set(sector_ids)
                | {
                    a.sector_id
                    for a in hits
                    if a.company_id is None and a.sector_id in scope.sector_ids
                }
            )
            if not company_ids and not sector_ids:
                return None
    elif trigger == AlertTrigger.EARNINGS_ANNOUNCEMENT.value:
        if facts.primary_event not in EARNINGS_EVENTS:
            return None
        named = [c for c, rel in facts.companies.items() if rel >= min_company]
        company_ids = [
            c
            for c in named
            if scope is None
            or c in scope.company_ids
            or facts.company_sectors.get(c) in scope.sector_ids
        ]
        if not company_ids:
            return None
    else:
        return None
    return _build_hit(trigger, facts, severity, company_ids, sector_ids)


def _build_hit(
    trigger: str,
    facts: ArticleFacts,
    severity: ImpactLevel | None,
    company_ids: Sequence[int],
    sector_ids: Sequence[int],
) -> Hit:
    tickers = [facts.tickers[c] for c in company_ids if c in facts.tickers][:6]
    sectors = [facts.sector_names[s] for s in sector_ids if s in facts.sector_names][:4]
    lines = []
    if facts.primary_event:
        lines.append(f"Event: {facts.primary_event.value}")
    if severity:
        lines.append(f"Estimated impact: {severity.value} (model estimate)")
    if tickers:
        lines.append("Stocks: " + ", ".join(tickers))
    if sectors:
        lines.append("Sectors: " + ", ".join(sectors))
    if facts.tone:
        lines.append(f"News tone: {facts.tone} (model reading of the wording)")
    lines.append(f"Source: {facts.source_name}")
    lines.append(ESTIMATE_NOTE)
    payload = {
        "trigger": trigger, "article_id": facts.id, "headline": facts.title, "url": facts.url,
        "source": facts.source_name, "published_at": to_utc_iso(facts.published_at),
        "event_type": facts.primary_event.value if facts.primary_event else None,
        "impact_level": severity.value if severity else None, "tickers": tickers, "sectors": sectors,
        "tone": facts.tone, "sentiment_score": facts.sentiment_score, "is_estimate": True,
        "is_sample": facts.is_sample,
    }  # fmt: skip
    return Hit(
        trigger=trigger, dedupe_key=f"article:{facts.id}", severity=severity,
        title=f"{LABELS[trigger]}: {facts.title}"[:280], message="\n".join(lines),
        company_id=company_ids[0] if len(company_ids) == 1 else None,
        sector_id=sector_ids[0] if len(sector_ids) == 1 and not company_ids else None,
        article_id=facts.id, payload=payload,
    )  # fmt: skip


# --- sentiment change -----------------------------------------------------------------------

SentRow = tuple[
    datetime, float, SentimentLabel, float, float | None
]  # published, weight, label, confidence, score


def weighted_avg(rows: Sequence[SentRow]) -> tuple[float | None, int]:
    scored = [(w, s) for _, w, _, _, s in rows if s is not None and w > 0]
    total = sum(w for w, _ in scored)
    return (sum(w * s for w, s in scored) / total if total else None), len(scored)


def sentiment_shift(
    current: Sequence[SentRow], baseline: Sequence[SentRow], *, min_current: int, min_baseline: int
) -> dict[str, float | int] | None:
    """Current vs baseline relevance-weighted sentiment, or None when either side has too few
    articles to say anything (never extrapolated from one headline)."""
    cur, n_cur = weighted_avg(current)
    base, n_base = weighted_avg(baseline)
    if cur is None or base is None or n_cur < min_current or n_base < min_baseline:
        return None
    return {"current": round(cur, 1), "baseline": round(base, 1), "change": round(cur - base, 1),
            "current_articles": n_cur, "baseline_articles": n_base}  # fmt: skip


def sentiment_hit(
    subject: str,
    kind: str,
    subject_id: int,
    shift: dict[str, float | int],
    day: str,
    window_hours: int,
) -> Hit:
    change = float(shift["change"])
    direction = "improved" if change > 0 else "worsened"
    message = (
        f"News sentiment for {subject} {direction} by {abs(change):.0f} points.\n"
        f"Last {window_hours}h: {shift['current']:+.0f} ({shift['current_articles']} articles); "
        f"earlier baseline: {shift['baseline']:+.0f} ({shift['baseline_articles']} articles).\n"
        "This is the tone of news coverage (a model reading of wording), not a price move. "
        "Not investment advice."
    )
    return Hit(
        trigger=AlertTrigger.SENTIMENT_CHANGE.value,
        dedupe_key=f"sentiment:{kind}:{subject_id}:{day}",
        severity=None,
        title=f"Sentiment change: {subject} {direction} ({change:+.0f})",
        message=message,
        company_id=subject_id if kind == "company" else None,
        sector_id=subject_id if kind == "sector" else None,
        payload={
            "trigger": "sentiment_change",
            "subject": subject,
            "kind": kind,
            **shift,
            "is_estimate": True,
        },  # fmt: skip
    )

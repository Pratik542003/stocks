import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import Direction, EventType, ImpactLevel, SentimentLabel, TimeHorizon
from app.services.impact.classifier import EventFinding
from app.services.impact.events import EVENTS
from app.services.impact.rules import (
    COMPANY_EFFECTS,
    COMPANY_EVENT_EFFECTS,
    MNA_ACQUIRER,
    MNA_CALLED_OFF_TARGET,
    MNA_TARGET,
    MNA_UNKNOWN_ROLE,
    REGULATORY_SOURCE_SECTOR,
    SECTOR_EFFECTS,
    VARIANT_PHRASES,
    CompanyEffect,
    Effect,
)

_MNA_VERB = re.compile(r"\b(to acquire|acquires?|acquired|to buy|buys?|to merge with|takeover of|to take over|open offer for)\b", re.IGNORECASE)
_RULE_CHANGE = re.compile(r"\b(norms?|regulations?|framework|guidelines?|circular|master (direction|circular)|rules?|directions?)\b", re.IGNORECASE)
_CHANGE_VERB = re.compile(
    r"\b(tighten\w*|eases?|easing|relax\w*|revis\w+|mandat\w+|introduc\w+|bans?|permits?|allows?|overhaul\w*|raises?|cuts?|hikes?|new (rules?|norms?|framework|guidelines?))\b",
    re.IGNORECASE,
)
_ENFORCEMENT_NOISE = re.compile(r"\b(against:?|remittance advice|recovery certificate|order for compliance|monetary penalty|penalty on|show[- ]cause|PAN:)", re.IGNORECASE)


class ImpactConfig(BaseModel):
    """Tunable impact parameters; severity thresholds must be strictly decreasing."""

    model_config = ConfigDict(extra="forbid")

    very_high: float = Field(0.70, gt=0, le=1)
    high: float = Field(0.50, gt=0, le=1)
    moderate: float = Field(0.30, gt=0, le=1)
    low: float = Field(0.15, gt=0, le=1)
    indirect_factor: float = Field(0.85, gt=0, le=1)  # a stock reached only through its sector
    hedge_factor: float = Field(0.6, gt=0, le=1)  # confidence kept when news is an expectation
    rule_certainty: float = Field(0.8, gt=0, le=1)  # trust in the textbook sector rules
    sentiment_fallback_certainty: float = Field(0.5, gt=0, le=1)
    sentiment_fallback_threshold: float = Field(20.0, ge=0, le=100)  # |tone score| needed to infer direction
    min_event_confidence: float = Field(0.45, ge=0, le=1)
    default_magnitude: float = Field(0.5, ge=0, le=1)  # used when the size of a move is not stated
    max_confidence: float = Field(0.90, gt=0, le=1)
    min_company_relevance: float = Field(0.30, ge=0, le=1)
    propagate_min_severity: float = Field(0.15, ge=0, le=1)
    max_assessments: int = Field(40, ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> "ImpactConfig":
        if not self.very_high > self.high > self.moderate > self.low:
            raise ValueError("thresholds must satisfy very_high > high > moderate > low")
        return self

    @classmethod
    def from_overrides(cls, overrides: dict[str, Any] | None) -> "ImpactConfig":
        return cls(**(overrides or {}))

    def level_for(self, severity: float) -> ImpactLevel:
        if severity >= self.very_high:
            return ImpactLevel.VERY_HIGH
        if severity >= self.high:
            return ImpactLevel.HIGH
        if severity >= self.moderate:
            return ImpactLevel.MODERATE
        if severity >= self.low:
            return ImpactLevel.LOW
        return ImpactLevel.NEGLIGIBLE


LEVEL_RANK = {ImpactLevel.NEGLIGIBLE: 0, ImpactLevel.LOW: 1, ImpactLevel.MODERATE: 2, ImpactLevel.HIGH: 3, ImpactLevel.VERY_HIGH: 4}


@dataclass(frozen=True)
class CompanyRef:
    company_id: int
    ticker: str
    name: str
    sector: str | None
    relevance: float
    confidence: float
    matched_text: str
    match_type: str


@dataclass(frozen=True)
class UniverseMember:
    company_id: int
    ticker: str
    name: str


@dataclass
class ImpactInput:
    title: str
    summary: str | None
    source_slug: str | None
    source_credibility: float
    events: list[EventFinding]
    companies: list[CompanyRef] = field(default_factory=list)
    sector_scores: dict[str, float] = field(default_factory=dict)
    universe: dict[str, list[UniverseMember]] = field(default_factory=dict)
    sentiment_label: SentimentLabel | None = None
    sentiment_score: float | None = None


@dataclass
class Assessment:
    sector: str | None
    company_id: int | None
    ticker: str | None
    company_name: str | None
    direction: Direction
    level: ImpactLevel
    severity: float
    confidence: float
    horizon: TimeHorizon
    relation: str  # direct | sector
    event: EventType
    variant: str | None
    reasoning: str
    evidence: list[str] = field(default_factory=list)
    relevance: float | None = None


@dataclass
class ImpactAnalysis:
    assessments: list[Assessment]
    overall_level: ImpactLevel
    notes: list[str]
    tone_note: str | None
    events_used: list[EventType]


class ImpactEngine:
    """Turns classified events into estimated effects on sectors and stocks.

    Direction comes from the *event and what it did* (a rate cut, crude rising, results
    missing) combined with configurable sector rules, not from the tone of the wording. All
    outputs are expectations from rules, labelled as estimates; none is a price forecast.
    """

    def __init__(self, config: ImpactConfig | None = None) -> None:
        self.cfg = config or ImpactConfig()

    # ---- numbers ----

    def _severity(self, importance: float, magnitude: float, credibility: float, strength: float, factor: float = 1.0) -> float:
        return importance * (0.5 + 0.5 * magnitude) * (0.6 + 0.4 * credibility) * strength * factor

    def _confidence(self, ev: EventFinding, credibility: float, target_certainty: float, variant_certain: bool = True) -> float:
        value = ev.confidence * target_certainty * (1.0 if variant_certain else 0.7)
        if ev.hedged:
            value *= self.cfg.hedge_factor
        return round(min(self.cfg.max_confidence, value * (0.7 + 0.3 * credibility)), 3)

    def _magnitude(self, ev: EventFinding) -> tuple[float, str]:
        if ev.magnitude is not None:
            return ev.magnitude, f"size stated in the text: {ev.magnitude:.2f} of scale"
        return self.cfg.default_magnitude, f"size not stated; mid-range {self.cfg.default_magnitude:.2f} assumed"

    # ---- main entry ----

    def assess(self, ctx: ImpactInput) -> ImpactAnalysis:
        events = [e for e in ctx.events if e.confidence >= self.cfg.min_event_confidence][:2]
        found: dict[tuple[int | None, str | None], Assessment] = {}
        notes: list[str] = []
        for ev in events:
            scope = EVENTS[ev.event].scope
            produced = (
                self._macro(ev, ctx, notes) if scope == "macro"
                else self._policy(ev, ctx, notes) if scope == "policy"
                else self._company(ev, ctx, notes)
            )  # fmt: skip
            for a in produced:
                self._merge(found, a)

        found = {k: a for k, a in found.items() if a.level != ImpactLevel.NEGLIGIBLE}
        ranked = sorted(found.values(), key=lambda a: (-a.severity, a.ticker or "", a.sector or ""))
        sector_rows = [a for a in ranked if a.company_id is None]
        company_rows = [a for a in ranked if a.company_id is not None]
        keep = (sector_rows + company_rows)[: self.cfg.max_assessments]
        keep.sort(key=lambda a: -a.severity)
        overall = max((a.level for a in keep), key=lambda lv: LEVEL_RANK[lv], default=ImpactLevel.NEGLIGIBLE)
        return ImpactAnalysis(keep, overall, notes, self._tone_note(ctx, keep), [e.event for e in events])

    # ---- merging and tone ----

    def _merge(self, found: dict[tuple[int | None, str | None], Assessment], a: Assessment) -> None:
        key = (a.company_id, a.sector if a.company_id is None else None)
        current = found.get(key)
        if current is None:
            found[key] = a
            return
        winner, other = (a, current) if a.severity > current.severity else (current, a)
        if {winner.direction, other.direction} == {Direction.BULLISH, Direction.BEARISH}:
            winner.direction = Direction.MIXED
            winner.reasoning += f" Another event in the same article points the other way: {other.reasoning}"
        winner.confidence = round(min(winner.confidence, other.confidence) if winner.direction == Direction.MIXED else max(winner.confidence, other.confidence), 3)
        found[key] = winner

    def _tone_note(self, ctx: ImpactInput, kept: list[Assessment]) -> str | None:
        if ctx.sentiment_label is None:
            return None
        lead = next((a for a in kept if a.direction in (Direction.BULLISH, Direction.BEARISH)), None)
        if lead is None:
            return None
        tone = ctx.sentiment_label
        clash = (tone == SentimentLabel.NEGATIVE and lead.direction == Direction.BULLISH) or (
            tone == SentimentLabel.POSITIVE and lead.direction == Direction.BEARISH
        )
        if not clash:
            return None
        target = lead.sector or lead.ticker
        return (
            f"The wording reads {tone.value}, but the expected effect on {target} is {lead.direction.value}: "
            f"{lead.reasoning} News tone and expected market effect are different things."
        )

    # ---- scopes ----

    def _evidence(self, ev: EventFinding, mag_note: str | None, credibility: float, extra: list[str] | None = None) -> list[str]:
        out = [f"event: {ev.event.value} ({ev.confidence:.2f}, {ev.method.value})"]
        if ev.variant:
            out.append(f"variant: {ev.variant}" + ("" if ev.variant_certain else " (weak evidence)"))
        if mag_note:
            out.append(mag_note)
        out.append(f"source credibility {credibility:.2f}")
        if ev.hedged:
            out.append("reported as an expectation, so confidence is reduced")
        return out + (extra or [])

    def _macro(self, ev: EventFinding, ctx: ImpactInput, notes: list[str]) -> list[Assessment]:
        d = EVENTS[ev.event]
        if ev.variant is None:
            notes.append(f"{ev.event.value}: could not tell what changed (for example cut vs hike), so no direction is assigned.")
            return []
        effects = SECTOR_EFFECTS.get((ev.event, ev.variant))
        if not effects:
            notes.append(f"{ev.event.value} ({VARIANT_PHRASES.get(ev.variant, ev.variant)}): no directional effect expected.")
            return []
        mag, mag_note = self._magnitude(ev)
        mentioned = {c.ticker: c for c in ctx.companies}
        overrides = COMPANY_EFFECTS.get((ev.event, ev.variant), {})
        phrase = VARIANT_PHRASES.get(ev.variant, ev.variant)
        out: list[Assessment] = []
        for eff in effects:
            sev = self._severity(d.importance, mag, ctx.source_credibility, eff.strength)
            level = self.cfg.level_for(sev)
            if level != ImpactLevel.NEGLIGIBLE and not eff.only:  # targeted effects make no sector-wide claim
                out.append(self._row(ev, d, ctx, sector=eff.sector, direction=eff.direction, severity=sev,
                                     certainty=self.cfg.rule_certainty, relation="sector",
                                     reasoning=f"{ev.event.value} ({phrase}): {eff.rationale}",
                                     evidence=self._evidence(ev, mag_note, ctx.source_credibility, [f"rule: {eff.sector} reacts {eff.direction.value.lower()} to {ev.event.value.lower()} {ev.variant}"])))  # fmt: skip
            for member in ctx.universe.get(eff.sector, []):
                if eff.only and member.ticker not in eff.only:
                    continue
                override = overrides.get(member.ticker)
                strength = override.strength if override else eff.strength
                direction = override.direction if override else eff.direction
                rationale = override.rationale if override else eff.rationale
                direct = member.ticker in mentioned
                factor = 1.0 if direct else self.cfg.indirect_factor
                sev_c = self._severity(d.importance, mag, ctx.source_credibility, strength, factor)
                if sev_c < self.cfg.propagate_min_severity:
                    continue
                note = "company-specific rule" if override else f"through its sector ({eff.sector})"
                out.append(self._row(ev, d, ctx, sector=eff.sector, direction=direction, severity=sev_c,
                                     certainty=self.cfg.rule_certainty * (1.0 if direct else self.cfg.indirect_factor),
                                     relation="direct" if direct else "sector", member=member,
                                     relevance=mentioned[member.ticker].relevance if direct else None,
                                     reasoning=f"{ev.event.value} ({phrase}): {rationale}",
                                     evidence=self._evidence(ev, mag_note, ctx.source_credibility, [f"{member.ticker}: {note}"])))  # fmt: skip
        return out

    def _policy(self, ev: EventFinding, ctx: ImpactInput, notes: list[str]) -> list[Assessment]:
        d = EVENTS[ev.event]
        if ev.variant is None:
            notes.append(f"{ev.event.value}: could not tell whether the stance is supportive or burdensome, so no direction is assigned.")
            return []
        tagged = {s: score for s, score in ctx.sector_scores.items() if score >= 0.4}
        if not tagged:
            notes.append(f"{ev.event.value}: no tracked sector was identified in the text, so no sector effect is assigned.")
            return []
        direction = Direction.BULLISH if ev.variant == "supportive" else Direction.BEARISH
        mag, mag_note = self._magnitude(ev)
        out: list[Assessment] = []
        mentioned = {c.ticker: c for c in ctx.companies}
        for sector, score in sorted(tagged.items(), key=lambda kv: -kv[1]):
            strength = 0.4 + 0.6 * score
            reasoning = f"{ev.event.value}: the article's stance is {ev.variant} toward {sector}."
            sev = self._severity(d.importance, mag, ctx.source_credibility, strength)
            if self.cfg.level_for(sev) != ImpactLevel.NEGLIGIBLE:
                out.append(self._row(ev, d, ctx, sector=sector, direction=direction, severity=sev, certainty=self.cfg.rule_certainty,
                                     relation="sector", reasoning=reasoning,
                                     evidence=self._evidence(ev, mag_note, ctx.source_credibility, [f"sector tag score {score:.2f}"])))  # fmt: skip
            for member in ctx.universe.get(sector, []):
                direct = member.ticker in mentioned
                sev_c = self._severity(d.importance, mag, ctx.source_credibility, strength, 1.0 if direct else self.cfg.indirect_factor)
                if sev_c >= self.cfg.propagate_min_severity:
                    out.append(self._row(ev, d, ctx, sector=sector, direction=direction, severity=sev_c, member=member,
                                         certainty=self.cfg.rule_certainty * (1.0 if direct else self.cfg.indirect_factor),
                                         relation="direct" if direct else "sector",
                                         relevance=mentioned[member.ticker].relevance if direct else None,
                                         reasoning=reasoning,
                                         evidence=self._evidence(ev, mag_note, ctx.source_credibility, [f"{member.ticker}: through its sector ({sector})"])))  # fmt: skip
        return out

    def _company(self, ev: EventFinding, ctx: ImpactInput, notes: list[str]) -> list[Assessment]:
        d = EVENTS[ev.event]
        mentions = [c for c in ctx.companies if c.relevance >= self.cfg.min_company_relevance and c.match_type != "group"]
        if not mentions:
            if ev.event == EventType.REGULATORY_ACTION:
                return self._market_wide_regulatory(ev, ctx, notes)
            notes.append(f"{ev.event.value}: no tracked company is named, so there is no stock-level estimate.")
            return []
        mag, mag_note = self._magnitude(ev)
        out: list[Assessment] = []
        for c in mentions:
            effect, certain, extra = self._company_effect(ev, c, ctx)
            if effect is None:
                continue
            sev = self._severity(d.importance, mag, ctx.source_credibility, effect.strength, 0.5 + 0.5 * c.relevance)
            if self.cfg.level_for(sev) == ImpactLevel.NEGLIGIBLE:
                continue
            certainty = (0.9 if certain else self.cfg.sentiment_fallback_certainty) * c.confidence
            out.append(self._row(ev, d, ctx, sector=c.sector, direction=effect.direction, severity=sev, certainty=certainty,
                                 relation="direct", relevance=c.relevance,
                                 member=UniverseMember(c.company_id, c.ticker, c.name),
                                 reasoning=f"{ev.event.value}: {effect.rationale}",
                                 evidence=self._evidence(ev, mag_note, ctx.source_credibility, [f"{c.ticker} named in text ({c.match_type}, confidence {c.confidence:.2f}, relevance {c.relevance:.2f})", *extra]),
                                 variant_certain=True))  # certainty already carries variant confidence  # fmt: skip
        return out

    def _company_effect(self, ev: EventFinding, c: CompanyRef, ctx: ImpactInput) -> tuple[CompanyEffect | None, bool, list[str]]:
        if ev.event == EventType.MERGERS_ACQUISITIONS:
            role = self._mna_role(c, ctx.title)
            if ev.variant == "called-off":
                return (MNA_CALLED_OFF_TARGET if role != "acquirer" else MNA_UNKNOWN_ROLE), role is not None, [f"deal role: {role or 'unclear'}"]
            effect = {"target": MNA_TARGET, "acquirer": MNA_ACQUIRER}.get(role or "", MNA_UNKNOWN_ROLE)
            return effect, role is not None, [f"deal role: {role or 'unclear'}"]
        if ev.variant is not None and (ev.event, ev.variant) in COMPANY_EVENT_EFFECTS:
            return COMPANY_EVENT_EFFECTS[(ev.event, ev.variant)], ev.variant_certain, []
        if ev.variant == "reaffirmed":
            return None, True, []  # nothing changed
        # No usable variant: fall back to the tone of the news, with lower certainty.
        score = ctx.sentiment_score
        if score is None:
            return CompanyEffect(Direction.NEUTRAL, 0.2, "The event type is known but its direction is not, and no sentiment is available."), False, ["variant unclear; no sentiment available"]
        thr = self.cfg.sentiment_fallback_threshold
        if score >= thr:
            return CompanyEffect(Direction.BULLISH, 0.4, "Direction is inferred from the positive tone of the news only, not from the event itself."), False, [f"variant unclear; direction from news tone ({score:+.0f})"]
        if score <= -thr:
            return CompanyEffect(Direction.BEARISH, 0.4, "Direction is inferred from the negative tone of the news only, not from the event itself."), False, [f"variant unclear; direction from news tone ({score:+.0f})"]
        return CompanyEffect(Direction.NEUTRAL, 0.2, "Neither the event nor the tone of the news points clearly either way."), False, [f"variant unclear; news tone is weak ({score:+.0f})"]

    @staticmethod
    def _mna_role(c: CompanyRef, title: str) -> str | None:
        verb = _MNA_VERB.search(title)
        pos = title.lower().find(c.matched_text.lower())
        if verb is None or pos < 0:
            return None
        return "acquirer" if pos < verb.start() else "target"

    def _market_wide_regulatory(self, ev: EventFinding, ctx: ImpactInput, notes: list[str]) -> list[Assessment]:
        d = EVENTS[ev.event]
        # Only genuine rule changes are market-wide. Orders, notices and penalties against some
        # other party are not, and would otherwise create a spurious sector estimate for every notice.
        if not (_RULE_CHANGE.search(ctx.title) and _CHANGE_VERB.search(ctx.title)) or _ENFORCEMENT_NOISE.search(ctx.title):
            notes.append(f"{ev.event.value}: an action against a party outside the tracked universe, not a market-wide rule change, so no estimate is assigned.")
            return []
        effect: Effect | None = None
        tagged = [s for s, sc in sorted(ctx.sector_scores.items(), key=lambda kv: -kv[1]) if sc >= 0.4]
        if tagged:
            effect = Effect(tagged[0], Direction.MIXED, 0.4, "Regulatory changes add compliance cost and uncertainty but can improve safeguards.")
        elif ctx.source_slug in REGULATORY_SOURCE_SECTOR:
            effect = REGULATORY_SOURCE_SECTOR[ctx.source_slug or ""]
        if effect is None:
            notes.append(f"{ev.event.value}: no tracked company or sector identified, so no estimate is assigned.")
            return []
        mag, mag_note = self._magnitude(ev)
        sev = self._severity(d.importance, mag, ctx.source_credibility, effect.strength)
        if self.cfg.level_for(sev) == ImpactLevel.NEGLIGIBLE:
            return []
        return [self._row(ev, d, ctx, sector=effect.sector, direction=effect.direction, severity=sev, certainty=self.cfg.rule_certainty,
                          relation="sector", reasoning=f"{ev.event.value}: {effect.rationale}",
                          evidence=self._evidence(ev, mag_note, ctx.source_credibility, ["market-wide rule change; no company named"]))]  # fmt: skip

    # ---- row construction ----

    def _row(
        self, ev: EventFinding, d: Any, ctx: ImpactInput, *, sector: str | None, direction: Direction, severity: float,
        certainty: float, relation: str, reasoning: str, evidence: list[str], member: UniverseMember | None = None,
        relevance: float | None = None, variant_certain: bool | None = None,
    ) -> Assessment:  # fmt: skip
        severity = round(severity, 4)
        return Assessment(
            sector=sector,
            company_id=member.company_id if member else None,
            ticker=member.ticker if member else None,
            company_name=member.name if member else None,
            direction=direction,
            level=self.cfg.level_for(severity),
            severity=severity,
            confidence=self._confidence(ev, ctx.source_credibility, certainty, ev.variant_certain if variant_certain is None else variant_certain),
            horizon=d.horizon,
            relation=relation,
            event=ev.event,
            variant=ev.variant,
            reasoning=reasoning,
            evidence=evidence,
            relevance=relevance,
        )

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from app.models.enums import ClassificationMethod, EventType
from app.services.entity_detection.semantic import Embedder
from app.services.impact.events import (
    EVENT_ORDER,
    EVENTS,
    HEDGES,
    NEGATIONS,
    SOURCE_PRIORS,
    SUPPRESS_FACTOR,
    EventDefinition,
    events_fingerprint,
)
from app.services.sentiment.text import SAMPLE_MARKER

RULES_VERSION = 2  # v2: amounts scrubbed before embedding, margin required for ML-only events
# Event types that are implicitly "positive" when recognised (no variant words needed).
DEFAULT_VARIANT: dict[EventType, str] = {EventType.ORDER_WIN: "win"}

# Money amounts ("Rs 500 crore") dominate short-text embeddings and make unrelated headlines
# look like order wins or deals, so they are replaced before embedding.
_AMOUNT = re.compile(
    r"(?:Rs\.?|₹|INR|US\$|\$|USD)\s?[\d,.]+(?:\s?(?:crore|lakh|million|billion|trillion|bn|mn|cr))?"
    r"|\b[\d,.]+\s?(?:crore|lakh|million|billion|trillion|bn|mn)\b",
    re.IGNORECASE,
)


def scrub_amounts(text: str) -> str:
    return _AMOUNT.sub("an amount", text)


@dataclass(frozen=True)
class EventConfig:
    ml_floor: float = 0.28  # cosine similarity below this carries no signal
    ml_ceiling: float = 0.60  # ...and this counts as a full match
    ml_weight: float = 0.8  # how much a full ML match can add to the rule score
    min_rule_confidence: float = 0.40  # rule-supported events need at least this
    min_ml_only_confidence: float = 0.65  # events supported by embeddings alone need more...
    ml_margin: float = 0.15  # ...and must beat the next-best event's ML score by this much
    max_events: int = 3
    lead_bonus: float = 0.05
    summary_chars: int = 400


@dataclass
class EventDoc:
    title: str
    summary: str | None = None
    source_slug: str | None = None


@dataclass
class EventFinding:
    event: EventType
    confidence: float
    method: ClassificationMethod
    rule_score: float
    ml_score: float | None
    matched: list[str] = field(default_factory=list)
    variant: str | None = None
    variant_certain: bool = False
    magnitude: float | None = None
    hedged: bool = False
    is_primary: bool = False
    first_position: int = 10**6  # where the earliest title match starts; headline subjects come first


def _noisy_or(values: Sequence[float]) -> float:
    miss = 1.0
    for v in values:
        miss *= 1 - v
    return 1 - miss


def detect_variant(definition: EventDefinition, title: str, summary: str) -> tuple[str | None, bool]:
    """(variant, certain). Title matches count double; negated matches ("no rate cut") are ignored."""
    scores: dict[str, float] = {}
    first: dict[str, int] = {}
    for spec in definition.variants:
        for text, weight, offset in ((title, 2.0, 0), (summary, 1.0, 10_000)):
            for m in spec.trigger.finditer(text):
                if spec.anchor is not None:
                    if spec.anchor_first:
                        region = text[max(0, m.start() - spec.window) : m.start()]
                    else:
                        region = text[max(0, m.start() - spec.window) : m.end() + spec.window]
                    if not spec.anchor.search(region):
                        continue
                if NEGATIONS.search(text[max(0, m.start() - 30) : m.start()]):
                    continue
                scores[spec.name] = scores.get(spec.name, 0.0) + weight
                first[spec.name] = min(first.get(spec.name, 10**9), offset + m.start())
    if not scores:
        return None, False
    ranked = sorted(scores, key=lambda k: (-scores[k], first[k]))
    best = ranked[0]
    if len(ranked) == 1:
        return best, True
    margin = scores[best] - scores[ranked[1]]
    return best, margin >= 1.0


_BPS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:bps|basis points?)", re.IGNORECASE)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per ?cent)", re.IGNORECASE)
_RATE_EVENTS = {EventType.RBI_MONETARY_POLICY, EventType.US_FED_POLICY, EventType.INTEREST_RATES}
_MOVE_EVENTS = {EventType.CRUDE_OIL, EventType.CURRENCY}
_RESULT_EVENTS = {EventType.CORPORATE_EARNINGS, EventType.QUARTERLY_RESULTS}


def extract_magnitude(event: EventType, text: str) -> float | None:
    """0..1 size of the move when the text states it; None when it does not (never guessed)."""
    if event in _RATE_EVENTS and (m := _BPS.search(text)):
        return round(min(1.0, 0.25 + float(m.group(1)) / 100), 2)  # 25 bps -> 0.5, 100 bps -> 1.0
    if event in _MOVE_EVENTS and (m := _PCT.search(text)):
        return round(min(1.0, 0.15 + float(m.group(1)) / 6), 2)  # 1% -> 0.32, 5% -> 0.98
    if event in _RESULT_EVENTS and (m := _PCT.search(text)):
        return round(min(1.0, 0.3 + float(m.group(1)) / 50), 2)
    return None


class EventClassifier:
    """Rule + optional embedding classifier. Rules give precise, explainable evidence; the
    embedding side catches phrasings the rules miss. Both are combined as a noisy-OR."""

    def __init__(self, embedder: Embedder | None = None, config: EventConfig | None = None) -> None:
        self.embedder = embedder
        self.config = config or EventConfig()
        self._prototypes: tuple[list[EventType], np.ndarray, list[int]] | None = None

    @property
    def version(self) -> str:
        sem = self.embedder.name.split("/")[-1] if self.embedder else "rules-only"
        return f"r{RULES_VERSION}.{events_fingerprint()}.{sem}"

    def warm_up(self) -> None:
        if self.embedder is not None:
            self._ensure_prototypes()

    def _ensure_prototypes(self) -> tuple[list[EventType], np.ndarray, list[int]]:
        if self._prototypes is None:
            assert self.embedder is not None
            texts: list[str] = []
            owner: list[int] = []  # index into EVENT_ORDER for each prototype text
            for i, event in enumerate(EVENT_ORDER):
                d = EVENTS[event]
                for text in (d.description, *d.examples):
                    texts.append(scrub_amounts(text))
                    owner.append(i)
            self._prototypes = (EVENT_ORDER, self.embedder.encode(texts), owner)
        return self._prototypes

    def _ml_scores(self, texts: Sequence[str]) -> list[dict[EventType, float]]:
        events, matrix, owner = self._ensure_prototypes()
        assert self.embedder is not None
        sims = self.embedder.encode(list(texts)) @ matrix.T  # (articles, prototypes)
        cfg = self.config
        out: list[dict[EventType, float]] = []
        for row in sims:
            best = [-1.0] * len(events)
            for j, s in enumerate(row):
                best[owner[j]] = max(best[owner[j]], float(s))
            out.append({
                e: min(1.0, max(0.0, (best[i] - cfg.ml_floor) / (cfg.ml_ceiling - cfg.ml_floor)))
                for i, e in enumerate(events)
            })  # fmt: skip
        return out

    def classify_many(self, docs: Sequence[EventDoc]) -> list[list[EventFinding]]:
        prepared = []
        for d in docs:
            title = SAMPLE_MARKER.sub("", d.title).strip()
            summary = SAMPLE_MARKER.sub("", d.summary or "").strip()[: self.config.summary_chars]
            prepared.append((title, summary, d.source_slug))
        ml = self._ml_scores([scrub_amounts(f"{t}. {s}" if s else t) for t, s, _ in prepared]) if self.embedder else None
        return [
            self._classify_one(title, summary, slug, ml[i] if ml else None)
            for i, (title, summary, slug) in enumerate(prepared)
        ]

    def classify(self, doc: EventDoc) -> list[EventFinding]:
        return self.classify_many([doc])[0]

    def _classify_one(
        self, title: str, summary: str, slug: str | None, ml: dict[EventType, float] | None
    ) -> list[EventFinding]:
        cfg = self.config
        findings: list[EventFinding] = []
        for event in EVENT_ORDER:
            d = EVENTS[event]
            weights: list[float] = []
            matched: list[str] = []
            lead = False
            first_pos = 10**6
            for pattern, weight in d.patterns:
                in_title = pattern.search(title)
                found = in_title or (pattern.search(summary) if summary else None)
                if found:
                    weights.append(weight if in_title else weight * 0.5)
                    lead = lead or bool(in_title and in_title.start() <= 12)
                    if in_title:
                        first_pos = min(first_pos, in_title.start())
                    if len(matched) < 5 and found.group(0).strip().lower() not in matched:
                        matched.append(found.group(0).strip().lower()[:60])
            prior = SOURCE_PRIORS.get(slug or "", {}).get(event)
            if prior and weights:  # a prior only strengthens text evidence; it never creates an event
                weights.append(prior)
                matched.append(f"source:{slug}")
            # The subject of a headline usually comes first, so a lead-position match wins ties.
            rule = min(0.95, _noisy_or(weights) + (cfg.lead_bonus if lead and weights else 0.0))
            suppressed = bool(d.suppressors) and any(p.search(title) for p in d.suppressors)
            if suppressed:
                rule *= SUPPRESS_FACTOR
            ml_score = ml[event] if ml is not None else None
            confidence = rule if ml_score is None else _noisy_or([rule, cfg.ml_weight * ml_score])
            if suppressed:  # the embedding side must not undo a "this is not that event" signal
                confidence *= SUPPRESS_FACTOR if ml_score is not None else 1.0
            if rule >= 0.2 and (ml_score or 0) >= 0.3:
                method = ClassificationMethod.HYBRID
            elif rule >= 0.2 or ml_score is None:
                method = ClassificationMethod.RULE
            else:
                method = ClassificationMethod.ML
            if method == ClassificationMethod.ML:
                runner_up = max((v for k, v in ml.items() if k != event), default=0.0) if ml else 0.0
                accepted = confidence >= cfg.min_ml_only_confidence and (ml_score or 0) - runner_up >= cfg.ml_margin
            else:
                accepted = confidence >= cfg.min_rule_confidence
            if not accepted:
                continue
            variant, certain = detect_variant(d, title, summary) if d.variants else (None, False)
            if variant is None and event in DEFAULT_VARIANT:
                variant, certain = DEFAULT_VARIANT[event], True
            findings.append(
                EventFinding(
                    event=event,
                    confidence=round(min(confidence, 0.97), 3),
                    method=method,
                    rule_score=round(rule, 3),
                    ml_score=None if ml_score is None else round(ml_score, 3),
                    matched=matched,
                    variant=variant,
                    variant_certain=certain,
                    magnitude=extract_magnitude(event, f"{title} {summary}"),
                    hedged=bool(HEDGES.search(title)),
                    first_position=first_pos,
                )
            )
        findings.sort(key=lambda f: (-f.confidence, f.first_position, -EVENTS[f.event].importance))
        findings = findings[: cfg.max_events]
        if findings:
            findings[0].is_primary = True
        return findings

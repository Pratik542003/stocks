import difflib
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.ml.finbert import ModelUnavailable
from app.models.enums import AliasType, MentionType
from app.services.entity_detection.lexicon import (
    BLOCKERS,
    CUE_WINDOW,
    EXCHANGE_PREFIXES,
    PREFIX_BLOCKERS,
    SECTOR_PATTERNS,
    STRICT_ALIASES,
    STRICT_CUES,
    STRICT_WINDOW,
    is_cue,
)
from app.services.entity_detection.matcher import CASE_SENSITIVE_TYPES, AliasIndex, tokenize
from app.services.entity_detection.ner import NerBackend
from app.services.entity_detection.normalize import normalize_alias
from app.services.entity_detection.semantic import SemanticProfiles
from app.services.entity_detection.types import (
    Candidate,
    CompanyMention,
    DetectionResult,
    Document,
    NerSpan,
    RejectedCandidate,
    SectorTag,
)
from app.services.entity_detection.universe import COMPANY_SUFFIXES, UNIVERSE_AS_OF
from app.services.sentiment.text import SAMPLE_MARKER

logger = logging.getLogger(__name__)

RULES_VERSION = 2  # v2: stricter exchange-name evidence and distinctive-token near-matching

# Words too generic to identify a company on their own when near-matching NER organisations.
GENERIC_NAME_TOKENS = frozenset(
    "bank banks finance financial services service small india indian industries ltd limited "
    "company corporation group holdings enterprises capital life insurance motors power steel energy".split()
)

BASE_CONFIDENCE = {
    AliasType.NAME: 0.90,
    AliasType.TICKER: 0.85,
    AliasType.ABBREVIATION: 0.80,
    AliasType.BRAND: 0.80,
    AliasType.FORMER_NAME: 0.70,  # e.g. "Tata Motors", now shared by two demerged companies
    AliasType.SUBSIDIARY: 0.70,
    AliasType.GROUP: 0.50,
}
MENTION_TYPE = {
    AliasType.NAME: MentionType.NAME,
    AliasType.TICKER: MentionType.TICKER,
    AliasType.ABBREVIATION: MentionType.TICKER,
    AliasType.BRAND: MentionType.BRAND,
    AliasType.FORMER_NAME: MentionType.FORMER_NAME,
    AliasType.SUBSIDIARY: MentionType.SUBSIDIARY,
    AliasType.GROUP: MentionType.GROUP,
}
MAX_EVIDENCE = 6


@dataclass(frozen=True)
class DetectorConfig:
    # Calibrated on ~20 real sentences with all-MiniLM-L6-v2: genuine uses of ambiguous names
    # scored 0.40-0.65, everyday uses 0.04-0.35. Small sample; tune with ENTITY_SEMANTIC_THRESHOLD.
    semantic_company_threshold: float = 0.38  # cosine similarity to a company profile
    sector_semantic_floor: float = 0.30
    sector_semantic_ceiling: float = 0.50
    min_sector_score: float = 0.30
    max_sectors: int = 5
    ner_min_score: float = 0.80
    fuzzy_cutoff: float = 0.88
    max_summary_chars: int = 1200
    title_weight: float = 1.0
    summary_weight: float = 0.65  # relevance of a company mentioned only in the summary


@dataclass
class _Prepared:
    text: str
    title_end: int
    title: str
    summary: str


@dataclass
class _Accepted:
    candidate: Candidate | None
    company_id: int
    mention_type: MentionType
    confidence: float
    text: str
    start: int
    evidence: list[str] = field(default_factory=list)


def _is_caps_text(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 12 and sum(c.isupper() for c in letters) / len(letters) > 0.8


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def _blocked_by(cand: Candidate, lowered: list[str]) -> list[str]:
    """Neighbouring words that turn a name into a different entity ("SBI Cards", "ITC Hotels")
    or into a venue ("at BSE")."""
    key = " ".join(cand.entry.tokens)
    after = {lowered[cand.tok_end]} if cand.tok_end < len(lowered) else set()
    before = {lowered[cand.tok_start - 1]} if cand.tok_start > 0 else set()
    hits = (before | after) & BLOCKERS.get(key, frozenset())
    hits |= before & PREFIX_BLOCKERS.get(key, frozenset())
    return sorted(hits)


class EntityDetector:
    """Finds tracked-universe companies and sectors in an article.

    Evidence layers: (1) dictionary match of names, tickers, brands, subsidiaries and groups;
    (2) casing and context rules for names that are also everyday words; (3) NER as evidence
    and for near-matches; (4) semantic similarity to company/sector descriptions. Rejected
    candidates are returned with reasons so false-positive guards are inspectable.
    """

    def __init__(
        self,
        index: AliasIndex,
        sector_names: Sequence[str],
        *,
        ner: NerBackend | None = None,
        semantic: SemanticProfiles | None = None,
        config: DetectorConfig | None = None,
    ) -> None:
        self.index = index
        self.sector_names = set(sector_names)
        self.ner = ner
        self.semantic = semantic
        self.config = config or DetectorConfig()
        self._fuzzy: dict[str, int] = {
            " ".join(e.tokens): e.company_id
            for e in index.entries
            if e.alias_type == AliasType.NAME and not e.ambiguous and len(" ".join(e.tokens)) >= 8
        }

    # ---- capabilities ----

    @property
    def version(self) -> str:
        ner = self.ner.name.split("/")[-1] if self.ner else "nolm"
        sem = self.semantic.embedder.name.split("/")[-1] if self.semantic else "nosem"
        return f"r{RULES_VERSION}.u{UNIVERSE_AS_OF.replace('-', '')}.{ner}.{sem}"

    def warm_up(self, *, strict: bool) -> None:
        """Load optional models now. With strict=False an unavailable model is dropped (and the
        version string changes accordingly); with strict=True the error propagates."""
        if self.ner is not None:
            try:
                self.ner.extract(["Warm up."])
            except ModelUnavailable as exc:
                if strict:
                    raise
                logger.warning("NER unavailable; continuing without it", extra={"error": str(exc)})
                self.ner = None
        if self.semantic is not None:
            try:
                self.semantic.score_articles(["Warm up."])
            except ModelUnavailable as exc:
                if strict:
                    raise
                logger.warning("semantic model unavailable; continuing without it", extra={"error": str(exc)})
                self.semantic = None

    # ---- public API ----

    def detect(self, doc: Document) -> DetectionResult:
        return self.detect_many([doc])[0]

    def detect_many(self, docs: Sequence[Document]) -> list[DetectionResult]:
        if not docs:
            return []
        prepared = [self._prepare(d) for d in docs]
        texts = [p.text for p in prepared]
        ner_all = self.ner.extract(texts) if self.ner else [[] for _ in texts]
        sem_all = self.semantic.score_articles(texts) if self.semantic else [None] * len(texts)
        return [self._detect_one(p, ner, sem) for p, ner, sem in zip(prepared, ner_all, sem_all, strict=True)]

    # ---- internals ----

    def _prepare(self, doc: Document) -> _Prepared:
        title = SAMPLE_MARKER.sub("", doc.title).strip()
        summary = SAMPLE_MARKER.sub("", doc.summary or "").strip()[: self.config.max_summary_chars]
        text = f"{title}\n{summary}" if summary else title
        return _Prepared(text, len(title), title, summary)

    def _detect_one(
        self,
        prepared: _Prepared,
        ner_spans: list[NerSpan],
        sem: tuple[dict[int, float], dict[str, float]] | None,
    ) -> DetectionResult:
        text = prepared.text
        tokens = tokenize(text)
        lowered = [t.lower() for t, _, _ in tokens]
        caps_text = _is_caps_text(text)
        candidates = self.index.find(tokens, text)
        result = DetectionResult()
        accepted: list[_Accepted] = []

        deferred: list[Candidate] = []
        for cand in candidates:
            verdict = self._basic_verdict(cand, caps_text, lowered)
            if verdict == "defer":
                deferred.append(cand)
            elif isinstance(verdict, str):
                result.rejected.append(RejectedCandidate(cand.entry.ticker, cand.text, verdict))
            else:
                accepted.append(verdict)

        confirmed_companies = {
            a.company_id
            for a in accepted
            if a.mention_type in (MentionType.NAME, MentionType.TICKER, MentionType.BRAND)
        }
        for cand in deferred:
            verdict = self._evidence_verdict(cand, lowered, ner_spans, sem, confirmed_companies)
            if isinstance(verdict, str):
                result.rejected.append(RejectedCandidate(cand.entry.ticker, cand.text, verdict))
            else:
                accepted.append(verdict)

        self._resolve_fuzzy(ner_spans, candidates, accepted, prepared)
        result.companies = self._aggregate(accepted, prepared)
        result.sectors = self._sectors(prepared, result.companies, sem)
        return result

    def _basic_verdict(self, cand: Candidate, caps_text: bool, lowered: list[str]) -> "_Accepted | str":
        """Accept, reject (returns the reason), or "defer" until context evidence is gathered."""
        e = cand.entry
        if e.alias_type in CASE_SENSITIVE_TYPES and not caps_text and cand.text != cand.text.upper():
            return f"case mismatch: '{cand.text}' is not the ticker/abbreviation '{e.alias}'"
        if e.alias_type == AliasType.GROUP:
            return self._accept(cand, BASE_CONFIDENCE[e.alias_type], [f"group name '{cand.text}'"])
        if e.ambiguous:
            if len(e.tokens) == 1 and not caps_text and e.alias_type not in CASE_SENSITIVE_TYPES \
                    and not cand.text[:1].isupper():
                return f"'{cand.text}' is lower-case, so it is a common word here"
            return "defer"  # context evidence (and blocker handling) comes next
        blocked = _blocked_by(cand, lowered)
        if blocked:
            return f"adjacent word {blocked} marks a different entity"
        return self._accept(cand, BASE_CONFIDENCE[e.alias_type], [f"{e.alias_type.value} match '{cand.text}'"])

    def _accept(self, cand: Candidate, confidence: float, evidence: list[str]) -> _Accepted:
        return _Accepted(cand, cand.entry.company_id, MENTION_TYPE[cand.entry.alias_type],
                         confidence, cand.text, cand.start, evidence)  # fmt: skip

    def _evidence_verdict(
        self,
        cand: Candidate,
        lowered: list[str],
        ner_spans: list[NerSpan],
        sem: tuple[dict[int, float], dict[str, float]] | None,
        confirmed_companies: set[int],
    ) -> "_Accepted | str":
        e = cand.entry
        strong: list[str] = []
        context: list[str] = []  # company-flavoured words nearby, or semantic similarity
        support: list[str] = []  # NER says organisation: supportive, never sufficient on its own
        negative: list[str] = []

        strict = " ".join(e.tokens) in STRICT_ALIASES
        if e.company_id in confirmed_companies:
            strong.append("corroborated by an unambiguous name of the same company")
        if not strict and cand.tok_start > 0 and lowered[cand.tok_start - 1] in EXCHANGE_PREFIXES:
            strong.append(f"exchange prefix '{lowered[cand.tok_start - 1].upper()}'")

        window = STRICT_WINDOW if strict else CUE_WINDOW
        lo, hi = max(0, cand.tok_start - window), min(len(lowered), cand.tok_end + window)
        for j in [*range(lo, cand.tok_start), *range(cand.tok_end, hi)]:
            if (lowered[j] in STRICT_CUES) if strict else is_cue(lowered[j]):
                context.append(f"company context word '{lowered[j]}'")
                break

        for span in ner_spans:
            if _overlaps(cand.start, cand.end, span.start, span.end) and span.score >= self.config.ner_min_score:
                if span.label == "ORG":
                    support.append("NER tags it as an organisation")
                else:
                    negative.append(f"NER tags it as {span.label}")

        if sem is not None and not strict:
            sim = sem[0].get(e.company_id, 0.0)
            if sim >= self.config.semantic_company_threshold:
                context.append(f"semantic similarity to company profile {sim:.2f}")

        blocked = _blocked_by(cand, lowered)
        if blocked and not strong:
            return f"adjacent word {blocked} marks a different meaning"
        if negative and not strong:
            return f"ambiguous name read as something else ({'; '.join(negative)})"
        if not strong and not context:
            return "ambiguous name without supporting company context"
        evidence = [*strong, *context, *support]
        confidence = min(0.90, 0.55 + 0.10 * len(evidence))
        return self._accept(cand, confidence, evidence)

    def _resolve_fuzzy(
        self,
        ner_spans: list[NerSpan],
        candidates: list[Candidate],
        accepted: list[_Accepted],
        prepared: _Prepared,
    ) -> None:
        """Organisations the NER model found that the dictionary missed, matched by near-spelling."""
        if not self.ner or not self._fuzzy:
            return
        known = {a.company_id for a in accepted}
        for span in ner_spans:
            if span.label != "ORG" or span.score < self.config.ner_min_score:
                continue
            if any(_overlaps(span.start, span.end, c.start, c.end) for c in candidates):
                continue
            words = normalize_alias(span.text).split()
            while words and words[-1] in COMPANY_SUFFIXES:
                words.pop()
            distinctive = [w for w in words if w not in GENERIC_NAME_TOKENS]
            if len(words) < 2 or not distinctive:  # "Small Finance Banks" names a category, not a firm
                continue
            key = " ".join(words)
            match = difflib.get_close_matches(key, list(self._fuzzy), n=1, cutoff=self.config.fuzzy_cutoff)
            if not match or self._fuzzy[match[0]] in known:
                continue
            their = " ".join(w for w in match[0].split() if w not in GENERIC_NAME_TOKENS)
            if difflib.SequenceMatcher(None, " ".join(distinctive), their).ratio() < self.config.fuzzy_cutoff:
                continue  # only the generic words matched, not the distinctive part of the name
            ratio = difflib.SequenceMatcher(None, key, match[0]).ratio()
            company_id = self._fuzzy[match[0]]
            known.add(company_id)
            accepted.append(
                _Accepted(None, company_id, MentionType.FUZZY_NAME, 0.65, span.text, span.start,
                          [f"NER organisation '{span.text}' near-matches '{match[0]}' ({ratio:.2f})"])
            )  # fmt: skip

    def _aggregate(self, accepted: list[_Accepted], prepared: _Prepared) -> list[CompanyMention]:
        by_company: dict[int, list[_Accepted]] = {}
        for a in accepted:
            by_company.setdefault(a.company_id, []).append(a)
        n = len(by_company)
        dilution = min(1.0, (3 / n) ** 0.5) if n else 1.0  # list-style stories dilute each company
        cfg = self.config

        mentions: list[CompanyMention] = []
        for company_id, items in by_company.items():
            best = max(items, key=lambda a: a.confidence)
            in_title = any(a.start < prepared.title_end for a in items)
            count = len(items)
            evidence: list[str] = []
            for a in items:
                for ev in a.evidence:
                    if ev not in evidence:
                        evidence.append(ev)
            position = cfg.title_weight if in_title else cfg.summary_weight
            frequency = 1 + 0.1 * min(count - 1, 3)
            relevance = min(1.0, best.confidence * position * frequency * dilution)
            mentions.append(
                CompanyMention(
                    company_id=company_id,
                    ticker=self.index.companies[company_id].ticker,
                    match_type=best.mention_type,
                    matched_text=best.text,
                    confidence=round(best.confidence, 3),
                    relevance=round(relevance, 3),
                    count=count,
                    in_title=in_title,
                    evidence=evidence[:MAX_EVIDENCE],
                )
            )
        return sorted(mentions, key=lambda m: -m.relevance)

    def _sectors(
        self,
        prepared: _Prepared,
        mentions: list[CompanyMention],
        sem: tuple[dict[int, float], dict[str, float]] | None,
    ) -> list[SectorTag]:
        cfg = self.config
        components: dict[str, dict[str, tuple[float, str]]] = {}

        def note(sector: str, source: str, score: float, evidence: str) -> None:
            if sector not in self.sector_names:
                return
            current = components.setdefault(sector, {}).get(source)
            if current is None or score > current[0]:
                components[sector][source] = (score, evidence)

        for m in mentions:
            sector = self.index.companies[m.company_id].sector
            if sector and m.match_type != MentionType.GROUP:
                note(sector, "company", 0.30 + 0.65 * m.relevance, f"company {m.ticker}")

        for sector, pattern in SECTOR_PATTERNS.items():
            title_hits = {h.lower() for h in pattern.findall(prepared.title)}
            summary_hits = {h.lower() for h in pattern.findall(prepared.summary)} - title_hits
            if not title_hits and not summary_hits:
                continue
            score = min(0.9, 0.45 * (len(title_hits) >= 1) + 0.2 * (len(title_hits) >= 2)
                        + 0.25 * (len(summary_hits) >= 1) + 0.10 * (len(summary_hits) >= 2))  # fmt: skip
            hits = sorted(title_hits | summary_hits)[:3]
            note(sector, "keyword", score, "keywords: " + ", ".join(hits))

        if sem is not None:
            span = cfg.sector_semantic_ceiling - cfg.sector_semantic_floor
            for sector, sim in sem[1].items():
                if sim >= cfg.sector_semantic_floor:
                    note(sector, "semantic", 0.8 * min(1.0, (sim - cfg.sector_semantic_floor) / span),
                         f"semantic similarity {sim:.2f}")  # fmt: skip

        tags: list[SectorTag] = []
        for sector, parts in components.items():
            score = min(0.95, max(s for s, _ in parts.values()) + 0.10 * (len(parts) - 1))
            if score >= cfg.min_sector_score:
                tags.append(SectorTag(sector, round(score, 3), sorted(parts), [ev for _, ev in parts.values()]))
        tags.sort(key=lambda t: -t.score)
        return tags[: cfg.max_sectors]

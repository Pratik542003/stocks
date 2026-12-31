from dataclasses import dataclass, field

from app.models.enums import AliasType, MentionType


@dataclass(frozen=True)
class CompanyInfo:
    company_id: int
    ticker: str
    name: str
    sector: str | None
    profile: str  # short business description used for the semantic check


@dataclass(frozen=True)
class AliasEntry:
    company_id: int
    ticker: str
    alias: str
    tokens: tuple[str, ...]  # lower-cased normalised tokens
    alias_type: AliasType
    ambiguous: bool


@dataclass(frozen=True)
class Candidate:
    """An alias found in the text, before it has been validated."""

    entry: AliasEntry
    start: int  # character offsets into the analysed text
    end: int
    tok_start: int  # token offsets (for neighbour checks)
    tok_end: int
    text: str  # the original text span, with its original casing


@dataclass(frozen=True)
class NerSpan:
    label: str  # ORG | PER | LOC | MISC
    start: int
    end: int
    text: str
    score: float


@dataclass
class CompanyMention:
    company_id: int
    ticker: str
    match_type: MentionType
    matched_text: str
    confidence: float
    relevance: float = 0.0
    count: int = 1
    in_title: bool = False
    evidence: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RejectedCandidate:
    ticker: str
    text: str
    reason: str


@dataclass
class SectorTag:
    sector: str
    score: float
    sources: list[str] = field(default_factory=list)  # company | keyword | semantic
    evidence: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Document:
    title: str
    summary: str | None = None


@dataclass
class DetectionResult:
    companies: list[CompanyMention] = field(default_factory=list)
    sectors: list[SectorTag] = field(default_factory=list)
    rejected: list[RejectedCandidate] = field(default_factory=list)  # kept for transparency

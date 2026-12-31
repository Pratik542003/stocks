from app.models.enums import MentionType
from app.schemas.common import APIModel


class DetectedCompany(APIModel):
    ticker: str
    name: str
    sector: str | None
    match_type: MentionType
    matched_text: str
    confidence: float
    relevance: float
    mention_count: int
    in_title: bool
    evidence: list[str] | None = None  # only in detail and ad-hoc analysis responses


class DetectedSector(APIModel):
    name: str
    slug: str
    score: float
    sources: list[str]
    evidence: list[str] | None = None

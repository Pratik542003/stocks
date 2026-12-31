import re
from collections.abc import Iterable, Sequence

from app.models.enums import AliasType
from app.services.entity_detection.normalize import normalize_alias
from app.services.entity_detection.types import AliasEntry, Candidate, CompanyInfo

# Same character class that normalize_alias keeps, so text tokens line up with alias tokens.
_TOKEN = re.compile(r"[A-Za-z0-9&]+")

# Aliases whose casing is meaningful: "LT" is the ticker, "Lt" is a military rank.
CASE_SENSITIVE_TYPES = frozenset({AliasType.TICKER, AliasType.ABBREVIATION})


def tokenize(text: str) -> list[tuple[str, int, int]]:
    """(token, start, end) triples, in original casing."""
    return [(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(text)]


class AliasIndex:
    """All aliases of the active universe, keyed by their normalised token sequence."""

    def __init__(self, entries: Iterable[AliasEntry], companies: Iterable[CompanyInfo]) -> None:
        self.companies: dict[int, CompanyInfo] = {c.company_id: c for c in companies}
        self._by_tokens: dict[tuple[str, ...], list[AliasEntry]] = {}
        self.entries: list[AliasEntry] = []
        for entry in entries:
            if entry.tokens:
                self._by_tokens.setdefault(entry.tokens, []).append(entry)
                self.entries.append(entry)
        self.max_len = max((len(t) for t in self._by_tokens), default=1)

    @classmethod
    def from_rows(
        cls, rows: Sequence[tuple[CompanyInfo, Sequence[tuple[str, AliasType, bool]]]]
    ) -> "AliasIndex":
        entries = [
            AliasEntry(info.company_id, info.ticker, alias, tuple(normalize_alias(alias).split()),
                       alias_type, ambiguous)
            for info, aliases in rows
            for alias, alias_type, ambiguous in aliases
        ]  # fmt: skip
        return cls(entries, [info for info, _ in rows])

    def lookup(self, tokens: tuple[str, ...]) -> list[AliasEntry]:
        return self._by_tokens.get(tokens, [])

    def find(self, text_tokens: list[tuple[str, int, int]], text: str) -> list[Candidate]:
        """Longest-match scan; matched tokens are consumed so matches never overlap."""
        lowered = [t.lower() for t, _, _ in text_tokens]
        found: list[Candidate] = []
        i = 0
        while i < len(text_tokens):
            for n in range(min(self.max_len, len(text_tokens) - i), 0, -1):
                entries = self._by_tokens.get(tuple(lowered[i : i + n]))
                if not entries:
                    continue
                start, end = text_tokens[i][1], text_tokens[i + n - 1][2]
                found.extend(
                    Candidate(e, start, end, i, i + n, text[start:end]) for e in entries
                )
                i += n
                break
            else:
                i += 1
        return found

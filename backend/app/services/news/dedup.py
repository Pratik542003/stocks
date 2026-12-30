from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.services.news.text import jaccard, numeric_tokens, title_tokens

MIN_TOKENS = 4  # shorter headlines ("Sensex opens higher") are too generic to link safely


@dataclass
class _Entry:
    canonical: Any  # database id (int) of the canonical article, or the not-yet-flushed object
    title_hash: str
    tokens: frozenset[str]
    numbers: frozenset[str]
    published_at: datetime


class DuplicateIndex:
    """Finds earlier coverage of the same story.

    Two headlines are linked when, within the time window, they are identical after
    normalisation, or their word sets overlap by at least `threshold` (Jaccard) AND they
    contain exactly the same numbers. The number guard stops "Sensex gains 300 points" from
    matching "Sensex gains 500 points". This is lexical matching only; paraphrased headlines
    are not caught (semantic matching arrives with the embeddings in a later phase).
    """

    def __init__(self, threshold: float, window: timedelta) -> None:
        self.threshold = threshold
        self.window = window
        self._entries: list[_Entry] = []

    def add(self, canonical: Any, title: str, title_hash: str, published_at: datetime) -> None:
        tokens = title_tokens(title)
        self._entries.append(
            _Entry(canonical, title_hash, tokens, numeric_tokens(tokens), published_at)
        )

    def find(
        self, title: str, title_hash: str, published_at: datetime, *, fuzzy: bool = True
    ) -> Any | None:
        """Return the canonical article for earlier coverage of this story, if any.

        With fuzzy=False only identical normalised titles match. Use that for official
        sources (regulators, exchanges), whose templated titles differ by a single word
        yet describe different documents.
        """
        tokens = title_tokens(title)
        if len(tokens) < MIN_TOKENS:
            return None
        numbers = numeric_tokens(tokens)
        best: tuple[float, Any] | None = None
        for entry in self._entries:
            if abs(entry.published_at - published_at) > self.window:
                continue
            if len(entry.tokens) < MIN_TOKENS:
                continue
            if entry.title_hash == title_hash:
                return entry.canonical
            if not fuzzy or entry.numbers != numbers:
                continue
            score = jaccard(tokens, entry.tokens)
            if score >= self.threshold and (best is None or score > best[0]):
                best = (score, entry.canonical)
        return best[1] if best else None

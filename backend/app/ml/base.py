import math
from collections.abc import Sequence
from typing import Protocol

# Canonical probability order used everywhere in this project.
Probs = tuple[float, float, float]  # (positive, negative, neutral)

CANONICAL_LABELS = ("positive", "negative", "neutral")


class SentimentClassifier(Protocol):
    """A blocking text classifier. Call it from a worker thread, never the event loop."""

    name: str
    description: str

    @property
    def version(self) -> str: ...

    def predict_proba(self, texts: Sequence[str]) -> list[Probs]: ...

    def artifact_uri(self) -> str | None: ...


_TERMINAL = (".", "!", "?", '"', "'", "”", "’", ")")


def ensure_terminal_punctuation(text: str) -> str:
    """End the text with a full stop if it has no sentence-final punctuation.

    FinBERT was fine-tuned on complete sentences, and unpunctuated headlines are out of
    distribution: the same headline can flip from Negative to Positive when a '.' is added.
    """
    text = text.strip()
    return text if not text or text.endswith(_TERMINAL) else text + "."


def normalise_probs(probs: Sequence[float]) -> Probs:
    """Validate and renormalise a (positive, negative, neutral) triple so it sums to 1."""
    if len(probs) != 3 or not all(math.isfinite(p) and p >= 0 for p in probs):
        raise ValueError(f"invalid probabilities: {probs!r}")
    total = sum(probs)
    if total <= 0:
        raise ValueError("probabilities sum to zero")
    return (probs[0] / total, probs[1] / total, probs[2] / total)

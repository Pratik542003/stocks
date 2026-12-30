import math
import re
from collections.abc import Sequence

from app.ml.base import Probs, normalise_probs

# A deliberately small, hand-written finance word list. This is a BASELINE for offline
# development and tests, not a substitute for FinBERT, and it is labelled as such everywhere.
POSITIVE_PHRASES = (
    "rate cut", "rate reduction", "above estimates", "ahead of estimates", "beats estimates",
    "record high", "record profit", "record sales", "strong sales", "higher allocation",
    "multi-year deal", "bags deal",
)  # fmt: skip
NEGATIVE_PHRASES = (
    "record low", "below estimates", "misses estimates", "net sellers", "cyber incident",
    "supply disruption", "rate hike", "profit warning", "weak demand",
)  # fmt: skip
POSITIVE_WORDS = frozenset(
    "profit profits growth gain gains surge surges surged rally rallies rallied jump jumps jumped "
    "rise rises rose beat beats strong upgrade upgraded upgrades bags wins secures approval "
    "approves boost boosts dividend bonus outperform recovery recovers expansion resilient "
    "improves improved higher".split()
)  # fmt: skip
NEGATIVE_WORDS = frozenset(
    "loss losses fall falls fell slump slumps plunge plunges plunged crash crashes decline "
    "declines declined drop drops dropped weak weakness downgrade downgraded probe fraud penalty "
    "penalised ban default bankruptcy insolvency layoffs recall concerns fears slips slipped "
    "slides tumble tumbles selloff breach lower worsens".split()
)  # fmt: skip
NEGATORS = frozenset("no not without never fails failed unable".split())

_TOKEN = re.compile(r"[a-z0-9&\-]+")
_HIT_LOGIT = 1.5  # strength of one cue word; deliberately modest so confidence stays low


def find_cues(text: str) -> list[tuple[str, int]]:
    """Return (cue, polarity) pairs, polarity +1 or -1, with simple negation handling."""
    lowered = text.lower()
    cues: list[tuple[str, int]] = []
    for phrase in POSITIVE_PHRASES:
        if phrase in lowered:
            cues.append((phrase, 1))
            lowered = lowered.replace(phrase, " ")
    for phrase in NEGATIVE_PHRASES:
        if phrase in lowered:
            cues.append((phrase, -1))
            lowered = lowered.replace(phrase, " ")
    tokens = _TOKEN.findall(lowered)
    for i, token in enumerate(tokens):
        polarity = 1 if token in POSITIVE_WORDS else -1 if token in NEGATIVE_WORDS else 0
        if not polarity:
            continue
        if i > 0 and tokens[i - 1] in NEGATORS:
            polarity = -polarity
        cues.append((token, polarity))
    return cues


class LexiconClassifier:
    name = "lexicon-baseline"
    description = (
        "Word-list baseline, NOT FinBERT. Low accuracy; for offline development and tests only."
    )

    @property
    def version(self) -> str:
        return "1"

    def artifact_uri(self) -> str | None:
        return None

    def predict_proba(self, texts: Sequence[str]) -> list[Probs]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> Probs:
        cues = find_cues(text)
        pos = sum(1 for _, p in cues if p > 0)
        neg = sum(1 for _, p in cues if p < 0)
        logits = (_HIT_LOGIT * pos, _HIT_LOGIT * neg, 1.0)  # neutral has a constant prior
        peak = max(logits)
        exps = [math.exp(v - peak) for v in logits]
        return normalise_probs(exps)

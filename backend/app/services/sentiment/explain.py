from collections.abc import Callable, Sequence

from app.ml.base import Probs
from app.services.sentiment.types import WordImpact

_STRIP = ".,;:!?()[]\"'“”‘’"


def occlusion_attribution(
    text: str,
    predict: Callable[[Sequence[str]], list[Probs]],
    *,
    top_k: int = 5,
    max_words: int = 60,
    min_impact: float = 0.01,
) -> list[WordImpact]:
    """Which words most support the predicted class?

    Each word is removed in turn and the model re-run; a word whose removal lowers the
    predicted class's probability the most is the most influential. This is real model
    behaviour (not a heuristic) but costs one inference per word, so it is on-demand only.
    """
    words = text.split()
    if len(words) < 2:
        return []
    considered = min(len(words), max_words)
    variants = [" ".join(words[:i] + words[i + 1 :]) for i in range(considered)]
    results = predict([text, *variants])
    base = results[0]
    target = max(range(3), key=lambda i: base[i])
    impacts = [
        WordImpact(words[i].strip(_STRIP), round(base[target] - results[i + 1][target], 4))
        for i in range(considered)
        if words[i].strip(_STRIP)
    ]
    ranked = sorted((w for w in impacts if w.impact >= min_impact), key=lambda w: -w.impact)
    return ranked[:top_k]

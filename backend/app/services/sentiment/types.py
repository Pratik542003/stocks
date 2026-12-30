from dataclasses import dataclass, field

from app.ml.base import Probs
from app.models.enums import SentimentLabel

CLOSE_MARGIN = 0.20  # below this gap between the top two classes, flag the result as uncertain
_ORDER = (SentimentLabel.NEUTRAL, SentimentLabel.POSITIVE, SentimentLabel.NEGATIVE)


@dataclass(frozen=True)
class WordImpact:
    word: str
    impact: float  # drop in the predicted class's probability when the word is removed


@dataclass(frozen=True)
class SentimentPrediction:
    label: SentimentLabel
    confidence: float  # the model's softmax probability for `label`; not a calibrated accuracy
    prob_positive: float
    prob_negative: float
    prob_neutral: float
    margin: float  # gap between the two most likely classes
    explanation: str
    top_words: list[WordImpact] = field(default_factory=list)

    @property
    def probs(self) -> Probs:
        return (self.prob_positive, self.prob_negative, self.prob_neutral)


def build_prediction(probs: Probs, model_name: str) -> SentimentPrediction:
    by_label = {
        SentimentLabel.POSITIVE: probs[0],
        SentimentLabel.NEGATIVE: probs[1],
        SentimentLabel.NEUTRAL: probs[2],
    }
    # Ties resolve to Neutral, the conservative choice.
    ranked = sorted(_ORDER, key=lambda lab: by_label[lab], reverse=True)
    label = ranked[0]
    confidence = by_label[label]
    margin = confidence - by_label[ranked[1]]
    text = (
        f"{model_name} classified the text as {label.value} with {confidence:.0%} confidence "
        f"(positive {probs[0]:.2f}, negative {probs[1]:.2f}, neutral {probs[2]:.2f})."
    )
    if margin < CLOSE_MARGIN:
        text += " The top two classes are close, so treat this as uncertain."
    text += " This describes the tone of the text, not an expected price move."
    return SentimentPrediction(
        label=label,
        confidence=confidence,
        prob_positive=probs[0],
        prob_negative=probs[1],
        prob_neutral=probs[2],
        margin=margin,
        explanation=text,
    )

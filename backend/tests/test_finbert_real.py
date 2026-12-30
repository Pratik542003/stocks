"""Tests against the real FinBERT weights. Skipped by default (needs torch, transformers and a
~440 MB download on first run). Enable with:  RUN_ML_TESTS=1 pytest tests/test_finbert_real.py
"""

import os

import pytest

from app.ml.finbert import FinBertClassifier, ml_packages_installed
from app.services.sentiment.types import build_prediction

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_ML_TESTS") != "1" or not ml_packages_installed(),
    reason="set RUN_ML_TESTS=1 and install requirements-ml.txt to run",
)


@pytest.fixture(scope="module")
def model() -> FinBertClassifier:
    return FinBertClassifier("ProsusAI/finbert", max_length=128, batch_size=4)


def _label(model, text):
    return build_prediction(model.predict_proba([text])[0], model.name).label.value


def test_clear_cases_map_to_the_right_labels(model):
    assert _label(model, "Net profit rose 12% year on year, above analyst estimates") == "Positive"
    assert _label(model, "Sensex plunges 800 points as FIIs dump stocks") == "Negative"
    assert _label(model, "RBI keeps repo rate unchanged") == "Neutral"


def test_trailing_punctuation_does_not_flip_the_result(model):
    # Regression: without normalisation this headline scored Negative, with a '.' Positive.
    headline = "TCS reports quarterly profit above estimates"
    assert model.predict_proba([headline]) == model.predict_proba([headline + "."])
    assert _label(model, headline) == "Positive"


def test_batching_gives_the_same_answers_and_version_is_a_commit_hash(model):
    texts = [f"Company {i} reports record profit" for i in range(9)] + ["Shares plunge on fraud probe"]
    batched = model.predict_proba(texts)
    singles = [model.predict_proba([t])[0] for t in texts]
    for a, b in zip(batched, singles, strict=True):
        assert a == pytest.approx(b, abs=1e-4)
    assert len(model.version) == 40 and model.version != "unknown"

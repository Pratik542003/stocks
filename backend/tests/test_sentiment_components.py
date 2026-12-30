from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.ml import finbert
from app.ml.base import normalise_probs
from app.ml.finbert import FinBertClassifier, ModelUnavailable, map_labels
from app.ml.lexicon import LexiconClassifier, find_cues
from app.models.enums import SentimentLabel
from app.services.sentiment.engine import SentimentEngine, SentimentUnavailable
from app.services.sentiment.explain import occlusion_attribution
from app.services.sentiment.scoring import ScoreConfig, ScoreInputs, compute_score
from app.services.sentiment.text import prepare_text
from app.services.sentiment.types import build_prediction

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


# ---------- model plumbing ----------


def test_map_labels_reads_model_config_order():
    assert map_labels({0: "positive", 1: "negative", 2: "neutral"}) == {
        "positive": 0, "negative": 1, "neutral": 2,
    }  # fmt: skip
    # a different variant with another order and capitalised names must still map correctly
    assert map_labels({0: "Neutral", 1: "Positive", 2: "Negative"})["positive"] == 1


def test_map_labels_rejects_non_sentiment_models():
    with pytest.raises(ValueError, match="positive/negative/neutral"):
        map_labels({0: "LABEL_0", 1: "LABEL_1", 2: "LABEL_2"})
    with pytest.raises(ValueError):
        map_labels({0: "positive", 1: "negative"})


@pytest.mark.parametrize("bad", [(float("nan"), 0.5, 0.5), (-0.1, 0.6, 0.5), (0, 0, 0), (0.5, 0.5)])
def test_normalise_probs_rejects_invalid(bad):
    with pytest.raises(ValueError):
        normalise_probs(bad)


def test_normalise_probs_sums_to_one():
    assert sum(normalise_probs((2, 1, 1))) == pytest.approx(1.0)


def test_finbert_without_packages_raises_model_unavailable(monkeypatch):
    monkeypatch.setattr(finbert, "ml_packages_installed", lambda: False)
    with pytest.raises(ModelUnavailable, match="requirements-ml"):
        FinBertClassifier().predict_proba(["x"])


# ---------- lexicon baseline ----------


@pytest.mark.parametrize(
    "text,label",
    [
        ("TCS reports record profit above estimates", SentimentLabel.POSITIVE),
        ("Sensex plunges as FIIs turn net sellers", SentimentLabel.NEGATIVE),
        ("Mainboard IPO opens for subscription", SentimentLabel.NEUTRAL),
    ],
)
def test_lexicon_labels(text, label):
    pred = build_prediction(LexiconClassifier().predict_proba([text])[0], "lexicon-baseline")
    assert pred.label == label


def test_lexicon_handles_negation_and_phrases():
    assert find_cues("no profit this quarter") == [("profit", -1)]  # negation flips polarity
    cues = dict(find_cues("Rupee hits record low"))
    assert cues == {"record low": -1}  # phrase wins over any single-word reading
    assert dict(find_cues("RBI announces rate cut"))["rate cut"] == 1


# ---------- prediction object ----------


def test_build_prediction_label_confidence_and_margin_note():
    clear = build_prediction((0.86, 0.05, 0.09), "m")
    assert clear.label == SentimentLabel.POSITIVE and clear.confidence == 0.86
    assert clear.margin == pytest.approx(0.77) and "uncertain" not in clear.explanation
    assert "not an expected price move" in clear.explanation

    close = build_prediction((0.40, 0.05, 0.55), "m")
    assert close.label == SentimentLabel.NEUTRAL and "uncertain" in close.explanation


def test_ties_resolve_to_neutral():
    assert build_prediction((0.4, 0.2, 0.4), "m").label == SentimentLabel.NEUTRAL


def test_prepare_text_strips_sample_marker_and_joins_summary():
    assert prepare_text("[SAMPLE] RBI cuts rate", "Details follow") == "RBI cuts rate. Details follow"
    assert prepare_text("Headline.", "Headline. more") == "Headline."
    assert prepare_text("Only title", None) == "Only title"
    assert prepare_text("Title", "Some summary", summary_chars=0) == "Title"


def test_prepare_text_cuts_summary_at_a_word_boundary():
    assert prepare_text("T", "one two three four", summary_chars=10) == "T. one two"
    assert len(prepare_text("T", "x" * 5000, summary_chars=100)) <= 103


def test_finbert_input_gets_terminal_punctuation():
    from app.ml.base import ensure_terminal_punctuation as fix

    assert fix("TCS reports profit") == "TCS reports profit."
    assert fix("Already done.") == "Already done."
    assert fix("Is it?") == "Is it?" and fix("  ") == ""


# ---------- explanation by occlusion ----------


def test_occlusion_finds_the_word_that_drives_the_prediction():
    classifier = LexiconClassifier()
    words = occlusion_attribution("Company reports strong profit today", classifier.predict_proba)
    assert {w.word for w in words[:2]} == {"strong", "profit"}
    assert all(w.impact > 0 for w in words)


def test_occlusion_on_single_word_returns_nothing():
    assert occlusion_attribution("Profit", LexiconClassifier().predict_proba) == []


# ---------- engine ----------


class CountingClassifier:
    name = "fake"
    description = "fake"
    version = "7"

    def __init__(self):
        self.calls: list[list[str]] = []

    def artifact_uri(self):
        return None

    def predict_proba(self, texts):
        self.calls.append(list(texts))
        return [(0.7, 0.2, 0.1)] * len(texts)


async def test_engine_classifies_identical_texts_once_and_preserves_order():
    fake = CountingClassifier()
    engine = SentimentEngine(Settings(_env_file=None, sentiment_backend="lexicon"), fake)
    out = await engine.predict(["a b", "c d", "a b"])
    assert len(out) == 3 and out[0] is out[2]
    assert fake.calls == [["a b", "c d"]]
    assert await engine.predict([]) == []


async def test_engine_turns_missing_ml_into_service_error():
    class Broken(CountingClassifier):
        def predict_proba(self, texts):
            raise ModelUnavailable("no weights")

    engine = SentimentEngine(Settings(_env_file=None), Broken())
    with pytest.raises(SentimentUnavailable) as exc:
        await engine.predict(["x"])
    assert exc.value.status_code == 503


def test_engine_backend_selection(monkeypatch):
    lexicon = SentimentEngine(Settings(_env_file=None, sentiment_backend="lexicon"))
    assert lexicon.backend == "lexicon" and not lexicon.is_loaded
    monkeypatch.setattr("app.services.sentiment.engine.ml_packages_installed", lambda: False)
    assert SentimentEngine(Settings(_env_file=None, sentiment_backend="auto")).backend == "lexicon"
    monkeypatch.setattr("app.services.sentiment.engine.ml_packages_installed", lambda: True)
    assert SentimentEngine(Settings(_env_file=None, sentiment_backend="auto")).backend == "finbert"


# ---------- scoring ----------


def _inputs(**kw) -> ScoreInputs:
    base = dict(
        prob_positive=0.8, prob_negative=0.1, model_confidence=0.8, source_credibility=0.9,
        published_at=NOW, now=NOW,
    )  # fmt: skip
    base.update(kw)
    return ScoreInputs(**base)


def test_score_signs_and_bounds():
    cfg = ScoreConfig()
    pos = compute_score(_inputs(), cfg)
    neg = compute_score(_inputs(prob_positive=0.05, prob_negative=0.9), cfg)
    neutral = compute_score(_inputs(prob_positive=0.1, prob_negative=0.1), cfg)
    assert pos.sentiment_score > 0 > neg.sentiment_score and neutral.sentiment_score == 0
    extreme = compute_score(_inputs(prob_positive=1.0, prob_negative=0.0, source_credibility=1.0), cfg)
    assert extreme.sentiment_score == 100.0
    for r in (pos, neg, neutral, extreme):
        assert -100 <= r.sentiment_score <= 100 and 0 <= r.impact_score <= 100
        assert 0 <= r.confidence_score <= 1


def test_unavailable_factors_are_reported_not_invented():
    result = compute_score(_inputs(), ScoreConfig())
    assert result.breakdown["unavailable_factors"] == [
        "company_relevance", "event_importance", "historical_reaction",
    ]  # fmt: skip
    factors = result.breakdown["impact"]["factors"]
    assert factors["event_importance"]["available"] is False
    used = [f["weight"] for f in factors.values() if f["available"]]
    assert sum(used) == pytest.approx(1.0, abs=1e-3)  # remaining weights renormalised
    assert result.breakdown["analysis_completeness"] == pytest.approx(0.65)

    full = compute_score(
        _inputs(company_relevance=0.9, event_importance=0.8, historical_reaction=0.5), ScoreConfig()
    )
    assert full.breakdown["unavailable_factors"] == []
    assert full.confidence_score > result.confidence_score  # more complete analysis, more confidence


def test_recency_halves_at_half_life():
    cfg = ScoreConfig(recency_half_life_hours=24)
    fresh = compute_score(_inputs(), cfg)
    aged = compute_score(_inputs(now=NOW + timedelta(hours=24)), cfg)
    assert fresh.breakdown["impact"]["factors"]["recency"]["value"] == 1.0
    assert aged.breakdown["impact"]["factors"]["recency"]["value"] == pytest.approx(0.5)
    assert aged.impact_score < fresh.impact_score
    assert aged.sentiment_score == fresh.sentiment_score  # recency affects impact, not direction


def test_duplicates_are_less_novel_and_coverage_raises_impact():
    cfg = ScoreConfig()
    original = compute_score(_inputs(), cfg)
    repeat = compute_score(_inputs(is_duplicate=True), cfg)
    assert abs(repeat.sentiment_score) < abs(original.sentiment_score)
    widely_covered = compute_score(_inputs(duplicate_count=5), cfg)
    assert widely_covered.impact_score > original.impact_score


def test_credibility_scales_sentiment_and_weights_are_configurable():
    low = compute_score(_inputs(source_credibility=0.2), ScoreConfig())
    high = compute_score(_inputs(source_credibility=0.95), ScoreConfig())
    assert abs(low.sentiment_score) < abs(high.sentiment_score)

    ignore_credibility = ScoreConfig.from_overrides({"reliability_weights": {"source_credibility": 0}})
    a = compute_score(_inputs(source_credibility=0.2), ignore_credibility)
    b = compute_score(_inputs(source_credibility=0.95), ignore_credibility)
    assert a.sentiment_score == b.sentiment_score


def test_config_overrides_merge_and_validate():
    cfg = ScoreConfig.from_overrides({"impact_weights": {"recency": 0.5}, "recency_half_life_hours": 6})
    assert cfg.impact_weights["recency"] == 0.5 and cfg.impact_weights["coverage"] == 0.10
    assert cfg.recency_half_life_hours == 6
    for bad in (
        {"impact_weights": {"vibes": 1}},
        {"impact_weights": {"recency": -1}},
        {"reliability_weights": {"source_credibility": 0, "novelty": 0, "company_relevance": 0}},
        {"recency_half_life_hours": 0},
        {"unknown_setting": 1},
    ):
        with pytest.raises(ValueError):
            ScoreConfig.from_overrides(bad)

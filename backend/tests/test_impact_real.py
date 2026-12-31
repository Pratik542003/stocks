"""Hybrid event classification with the real embedding model (about 90 MB on first run).
Skipped by default. Enable with:  RUN_ML_TESTS=1 pytest tests/test_impact_real.py

The cases are a small hand-written dev set (the rules were improved while looking at it), so
this is a regression guard and a smoke test, not an accuracy benchmark.
"""

import os

import pytest

from app.ml.finbert import ml_packages_installed
from app.models.enums import EventType as E
from app.services.entity_detection.semantic import (
    SentenceTransformerEmbedder,
    sentence_transformers_installed,
)
from app.services.impact.classifier import EventClassifier, EventDoc

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_ML_TESTS") != "1" or not ml_packages_installed() or not sentence_transformers_installed(),
    reason="set RUN_ML_TESTS=1 and install requirements-ml.txt to run",
)

POSITIVES = [
    ("Central bank governor says liquidity will stay ample, policy stance unchanged", E.RBI_MONETARY_POLICY),
    ("MPC votes to leave benchmark lending rate untouched", E.RBI_MONETARY_POLICY),
    ("Powell signals patience as US central bank weighs next move", E.US_FED_POLICY),
    ("Retail prices climbed faster than expected last month", E.INFLATION),
    ("Economy expanded at the weakest pace in six quarters", E.GDP),
    ("Indian currency touches all-time low against greenback", E.CURRENCY),
    ("Fighting intensifies near border, markets turn cautious", E.GEOPOLITICAL),
    ("Finance Minister to present annual fiscal plan on February 1", E.UNION_BUDGET),
    ("Firm posts 12% jump in bottom line, tops forecasts", E.CORPORATE_EARNINGS),
    ("Company to take over smaller rival for Rs 2,000 crore", E.MERGERS_ACQUISITIONS),
    ("Market watchdog bars promoter from securities market for two years", E.REGULATORY_ACTION),
    ("Share sale opens today; issue priced at Rs 300-315 per share", E.IPO),
    ("Overseas funds dump Indian equities worth Rs 3,000 crore", E.FII_DII_ACTIVITY),
    ("World lender trims forecast for global output next year", E.GLOBAL_ECONOMIC),
    ("Group chief executive to retire, board names successor", E.MANAGEMENT_CHANGE),
    ("Engineering major lands Rs 1,200 crore contract from state utility", E.ORDER_WIN),
    ("Agency raises outlook on lender to positive, affirms AA rating", E.CREDIT_RATING),
    ("Board recommends Rs 10 per share payout to shareholders", E.DIVIDEND_SPLIT),
]
NEGATIVES = [
    "Cricket team wins test series against Australia",
    "Heavy rain forecast for Mumbai over the weekend",
    "New smartphone launched with improved camera",
    "Lt Governor inaugurates new metro line extension",
    "Bollywood film crosses Rs 500 crore at box office",  # money amounts must not look like orders
    "Local school wins national science competition",
]


@pytest.fixture(scope="module")
def hybrid() -> EventClassifier:
    clf = EventClassifier(SentenceTransformerEmbedder())
    clf.warm_up()
    return clf


@pytest.mark.parametrize("title,event", POSITIVES)
def test_phrasings_the_rules_alone_would_struggle_with(hybrid, title, event):
    found = hybrid.classify(EventDoc(title))
    assert found and found[0].event == event, [(f.event.value, f.confidence, f.method.value) for f in found]


@pytest.mark.parametrize("title", NEGATIVES)
def test_non_market_headlines_stay_unclassified(hybrid, title):
    assert hybrid.classify(EventDoc(title)) == []


def test_oil_headline_is_recognised_as_crude_even_when_geopolitics_is_mentioned(hybrid):
    events = {f.event for f in hybrid.classify(EventDoc("Oil jumps as Middle East supply worries mount"))}
    assert E.CRUDE_OIL in events


def test_the_embedding_side_adds_recall_over_rules_alone(hybrid):
    rules = EventClassifier()
    hybrid_hits = sum(1 for t, e in POSITIVES if (f := hybrid.classify(EventDoc(t))) and f[0].event == e)
    rule_hits = sum(1 for t, e in POSITIVES if (f := rules.classify(EventDoc(t))) and f[0].event == e)
    assert hybrid_hits >= rule_hits and hybrid_hits >= len(POSITIVES) - 1

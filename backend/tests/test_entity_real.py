"""Tests with the real NER and embedding models (about 520 MB on first run).
Skipped by default. Enable with:  RUN_ML_TESTS=1 pytest tests/test_entity_real.py
"""

import os

import pytest

from app.ml.finbert import ml_packages_installed
from app.services.entity_detection.catalog import universe_index
from app.services.entity_detection.detector import DetectorConfig, EntityDetector
from app.services.entity_detection.ner import TransformersNer
from app.services.entity_detection.semantic import (
    SemanticProfiles,
    SentenceTransformerEmbedder,
    sentence_transformers_installed,
)
from app.services.entity_detection.types import Document

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_ML_TESTS") != "1" or not ml_packages_installed() or not sentence_transformers_installed(),
    reason="set RUN_ML_TESTS=1 and install requirements-ml.txt to run",
)


@pytest.fixture(scope="module")
def detector() -> EntityDetector:
    index, profiles, descriptions = universe_index()
    semantic = SemanticProfiles(SentenceTransformerEmbedder(), profiles, descriptions)
    return EntityDetector(index, list(descriptions), ner=TransformersNer(), semantic=semantic, config=DetectorConfig())


def tickers(detector, text):
    return sorted(m.ticker for m in detector.detect(Document(text)).companies)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Titan reports strong festive demand for watches and jewellery", ["TITAN"]),  # no cue word: semantic
        ("Trent opens 40 new Zudio stores this quarter", ["TRENT"]),
        ("IndiGo adds new flights as air passenger traffic grows", ["INDIGO"]),
        ("Eternal's Blinkit expands quick commerce to new cities", ["ETERNAL"]),
        ("BEL bags defence electronics order worth Rs 500 crore", ["BEL"]),
        ("Infosys Ltd. wins deal from European bank", ["INFY"]),
        ("Hindustan Unilever Limited and Nestle India raise prices", ["HINDUNILVR", "NESTLEIND"]),
    ],
)
def test_real_uses_of_ambiguous_names_are_found(detector, text, expected):
    assert tickers(detector, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Titan submarine search ends after debris found",  # NER calls it an ORG; semantic and cues disagree
        "Saturn's moon Titan has methane lakes",
        "Trent Alexander-Arnold signs contract extension at Liverpool",
        "Eternal flame lit at memorial for war heroes",
        "Indigo dye prices rise as textile demand picks up",
        "Reliance on imports rises as crude climbs",
        "Lt Governor inaugurates new metro line extension",
        "BSE Sensex ends 400 points higher led by banks",
        "The bel on the door rang twice",
    ],
)
def test_real_false_positives_stay_rejected(detector, text):
    assert tickers(detector, text) == []

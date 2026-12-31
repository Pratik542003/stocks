import numpy as np
import pytest

from app.ml.finbert import ModelUnavailable
from app.models.enums import ClassificationMethod
from app.models.enums import EventType as E
from app.services.impact.classifier import (
    EventClassifier,
    EventConfig,
    EventDoc,
    detect_variant,
    extract_magnitude,
    scrub_amounts,
)
from app.services.impact.events import EVENT_ORDER, EVENTS, events_fingerprint
from app.services.impact.service import EventService
from tests.conftest import make_settings


@pytest.fixture(scope="module")
def clf() -> EventClassifier:
    return EventClassifier()  # rules only


def top(clf, title, summary=None, source=None):
    found = clf.classify(EventDoc(title, summary, source))
    return found[0] if found else None


# ---------- catalogue ----------


def test_every_event_type_except_other_is_defined():
    assert set(EVENT_ORDER) == {e for e in E if e != E.OTHER}
    assert len(EVENT_ORDER) == 21
    for d in EVENTS.values():
        assert 0 < d.importance <= 1 and d.patterns and d.description and d.examples


# ---------- rule classification (headline phrasings from the brief) ----------


@pytest.mark.parametrize(
    "title,event,variant",
    [
        ("RBI announces repo rate reduction of 25 bps", E.RBI_MONETARY_POLICY, "easing"),
        ("RBI hikes repo rate by 50 basis points", E.RBI_MONETARY_POLICY, "tightening"),
        ("RBI keeps repo rate unchanged, retains stance", E.RBI_MONETARY_POLICY, "hold"),
        ("US Federal Reserve holds rates steady, signals cautious outlook", E.US_FED_POLICY, "hold"),
        ("Fed cuts interest rates for the first time this year", E.US_FED_POLICY, "easing"),
        ("India's retail inflation eases to 4.2% in November", E.INFLATION, "easing"),
        ("CPI inflation surges on vegetable prices", E.INFLATION, "rising"),
        ("India GDP growth slows to 5.4% in second quarter", E.GDP, "weak"),
        ("Brent crude surges 4% on supply disruption fears", E.CRUDE_OIL, "rising"),
        ("Oil prices fall as OPEC raises output", E.CRUDE_OIL, "falling"),
        ("Rupee slips against dollar", E.CURRENCY, "weakening"),
        ("Rupee gains on foreign inflows", E.CURRENCY, "strengthening"),
        ("FIIs net sellers for third straight session", E.FII_DII_ACTIVITY, "outflow"),
        ("Ceasefire agreed in the Middle East conflict", E.GEOPOLITICAL, "de-escalation"),
        ("Tensions escalate as missiles hit border town", E.GEOPOLITICAL, "escalation"),
        ("Union Budget proposes higher allocation for defence", E.UNION_BUDGET, "supportive"),
        ("Infosys bags multi-year deal from European client", E.ORDER_WIN, "win"),
        ("CRISIL upgrades company's rating to AAA", E.CREDIT_RATING, "upgrade"),
        ("Moody's downgrades outlook to negative", E.CREDIT_RATING, "downgrade"),
        ("Board declares interim dividend and bonus issue", E.DIVIDEND_SPLIT, "payout"),
        ("Company appoints new CEO", E.MANAGEMENT_CHANGE, "appointment"),
        ("CFO resigns with immediate effect", E.MANAGEMENT_CHANGE, "departure"),
        ("SEBI imposes penalty on promoter", E.REGULATORY_ACTION, "adverse"),
        ("TCS reports quarterly profit above estimates", E.QUARTERLY_RESULTS, "beat"),
        ("Q3 results: net profit falls 18% as margins shrink", E.QUARTERLY_RESULTS, "miss"),
        ("Mainboard IPO opens for subscription; price band announced", E.IPO, None),
        ("Tata Motors reports strong monthly passenger vehicle sales", E.CORPORATE_EARNINGS, "beat"),
    ],
)
def test_event_and_variant_from_the_headline(clf, title, event, variant):
    found = top(clf, title)
    assert found is not None and found.event == event, [(f.event.value, f.confidence) for f in clf.classify(EventDoc(title))]
    assert found.variant == variant
    assert 0 < found.confidence <= 0.97 and found.method == ClassificationMethod.RULE and found.is_primary


@pytest.mark.parametrize(
    "title",
    [
        "Cricket team wins test series against Australia",
        "Heavy rain forecast for Mumbai over the weekend",
        "Lt Governor inaugurates new metro line extension",
        "Local school wins national science competition",
    ],
)
def test_non_market_news_gets_no_event(clf, title):
    assert clf.classify(EventDoc(title)) == []


def test_subject_order_stops_the_wrong_variant(clf):
    # "slips" belongs to the rupee, "climb" to oil prices; nearness alone would confuse them.
    found = {f.event: f.variant for f in clf.classify(EventDoc("Rupee slips against dollar as oil prices climb"))}
    assert found[E.CURRENCY] == "weakening" and found[E.CRUDE_OIL] == "rising"
    assert top(clf, "Rupee slips against dollar as oil prices climb").event == E.CURRENCY  # the subject leads


def test_rate_variants_need_a_rate_word_nearby(clf):
    # "raises" must not read as tightening when it refers to a forecast
    found = top(clf, "RBI raises GDP forecast for the year")
    assert found is not None and found.event != E.RBI_MONETARY_POLICY or found.variant != "tightening"


def test_negation_and_hedging(clf):
    assert top(clf, "RBI does not cut repo rate, keeps stance neutral").variant == "hold"
    hedged = top(clf, "RBI may cut repo rate in February, say economists")
    assert hedged.variant == "easing" and hedged.hedged is True
    assert top(clf, "RBI cuts repo rate by 25 bps").hedged is False


def test_ambiguous_variants_are_flagged_uncertain():
    d = EVENTS[E.RBI_MONETARY_POLICY]
    assert detect_variant(d, "RBI cuts repo rate by 25 bps", "") == ("easing", True)
    assert detect_variant(d, "RBI weighs a repo rate cut but also a hike", "") [1] is False
    assert detect_variant(d, "Policy meeting begins today", "") == (None, False)


def test_variant_can_come_from_the_summary_at_lower_weight(clf):
    found = top(clf, "RBI monetary policy announced", "The central bank cut the repo rate.")
    assert found.event == E.RBI_MONETARY_POLICY and found.variant == "easing"


def test_source_priors_help_but_do_not_invent_events(clf):
    title = "Recovery Certificate No. 7981 against a broker"
    boosted, plain = top(clf, title, source="sebi"), top(clf, title)
    assert boosted.event == plain.event == E.REGULATORY_ACTION
    assert "source:sebi" in boosted.matched and boosted.confidence > plain.confidence
    assert clf.classify(EventDoc("Weekly statistical supplement", None, "sebi")) == []  # a prior alone never creates an event


# ---------- magnitude ----------


@pytest.mark.parametrize(
    "event,text,expected",
    [
        (E.RBI_MONETARY_POLICY, "repo rate cut by 25 bps", 0.5),
        (E.RBI_MONETARY_POLICY, "hikes by 100 basis points", 1.0),
        (E.CRUDE_OIL, "Brent surges 3%", 0.65),
        (E.CURRENCY, "rupee falls 0.6 per cent", 0.25),
        (E.QUARTERLY_RESULTS, "net profit up 25%", 0.8),
        (E.RBI_MONETARY_POLICY, "repo rate cut", None),  # size not stated: never guessed
        (E.IPO, "IPO subscribed 20%", None),
    ],
)
def test_magnitude_only_when_stated(event, text, expected):
    got = extract_magnitude(event, text)
    assert got == (pytest.approx(expected, abs=0.01) if expected is not None else None)


# ---------- hybrid with embeddings (fake model) ----------


class FakeEmbedder:
    """Embeds by keyword buckets, one dimension per event, so similarity is controllable."""

    name = "fake/emb"

    def __init__(self, keyword_to_event, texts_seen=None):
        self.keywords = keyword_to_event
        self.seen = texts_seen if texts_seen is not None else []

    def encode(self, texts):
        self.seen.extend(texts)
        out = np.zeros((len(texts), len(EVENT_ORDER)), dtype=np.float32)
        for i, t in enumerate(texts):
            low = t.lower()
            for kw, ev in self.keywords.items():
                if kw in low:
                    out[i, EVENT_ORDER.index(ev)] = 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1
        return out / norms


def test_embeddings_recover_an_event_the_rules_miss_and_lift_agreeing_ones():
    emb = FakeEmbedder({"central bank governor": E.RBI_MONETARY_POLICY, "repo rate": E.RBI_MONETARY_POLICY, "liquidity will": E.RBI_MONETARY_POLICY})
    clf = EventClassifier(emb, EventConfig(ml_floor=0.0, ml_ceiling=1.0))
    ml_only = clf.classify(EventDoc("Central bank governor says liquidity will stay ample"))[0]
    assert ml_only.event == E.RBI_MONETARY_POLICY and ml_only.method == ClassificationMethod.ML
    assert ml_only.rule_score == 0 and ml_only.ml_score == 1.0
    both = clf.classify(EventDoc("RBI cuts repo rate by 25 bps"))[0]
    rules_only = EventClassifier().classify(EventDoc("RBI cuts repo rate by 25 bps"))[0]
    assert both.method == ClassificationMethod.HYBRID and both.confidence > rules_only.confidence


def test_ml_only_events_need_a_margin_over_the_runner_up():
    emb = FakeEmbedder({"reserve ratios": E.RBI_MONETARY_POLICY, "readings": E.INFLATION})  # in prototypes, not in rules
    clf = EventClassifier(emb, EventConfig(ml_floor=0.0, ml_ceiling=1.0))
    assert clf.classify(EventDoc("Reserve ratios and readings discussed")) == []  # two equally close events
    assert clf.classify(EventDoc("Reserve ratios discussed"))[0].event == E.RBI_MONETARY_POLICY


def test_money_amounts_are_scrubbed_before_embedding():
    assert scrub_amounts("Film crosses Rs 500 crore; firm wins $2 billion order; 1,200 crore deal") == (
        "Film crosses an amount; firm wins an amount order; an amount deal"
    )
    seen: list[str] = []
    EventClassifier(FakeEmbedder({}, seen)).classify(EventDoc("Bollywood film crosses Rs 500 crore"))
    assert all("crore" not in t for t in seen)  # prototypes and the article text alike


def test_version_tracks_rules_and_model_and_fingerprint_is_stable():
    assert events_fingerprint() == events_fingerprint()
    assert EventClassifier().version.endswith(".rules-only")
    assert EventClassifier(FakeEmbedder({})).version.endswith(".emb")
    assert EventClassifier().version != EventClassifier(FakeEmbedder({})).version


async def test_event_service_degrades_to_rules_when_embeddings_cannot_load():
    class Broken:
        name = "broken/emb"

        def encode(self, texts):
            raise ModelUnavailable("weights missing")

    service = EventService(make_settings(), Broken())
    classifier = await service.classifier()
    assert classifier.embedder is None and classifier.version.endswith(".rules-only")
    strict = EventService(make_settings(entity_semantic_backend="sentence-transformers"), Broken())
    with pytest.raises(Exception, match="weights missing"):
        await strict.classifier()


def test_sample_fixtures_are_classified_as_labelled(clf):
    """A hand-written dev set (the rules were tuned while looking at it): a smoke test, not a benchmark."""
    from app.services.news.fetchers.sample import SAMPLE_ARTICLES

    wrong = []
    for a in SAMPLE_ARTICLES:
        found = clf.classify(EventDoc(a["title"]))
        got = found[0].event.value if found else E.OTHER.value
        if got != a["labels"]["event"]:
            wrong.append((a["title"][:50], got, a["labels"]["event"]))
    assert wrong == []


# Regressions found by reviewing classifications of live articles.


def test_routine_liquidity_auctions_are_not_policy_decisions(clf):
    assert clf.classify(EventDoc("RBI to conduct 14-day Variable Rate Repo (VRR) auction under LAF on December 30")) == []
    assert top(clf, "RBI cuts repo rate by 25 bps").event == E.RBI_MONETARY_POLICY  # real decisions are unaffected


def test_investors_in_a_name_do_not_make_a_foreign_inflow(clf):
    found = {f.event: f for f in clf.classify(EventDoc("Securities and Exchange Board of India (Foreign Portfolio Investors) Regulations amended"))}
    assert E.REGULATORY_ACTION in found
    assert found[E.FII_DII_ACTIVITY].variant is None  # the word 'Investors' is part of a name, not buying
    assert top(clf, "Foreign investors invest Rs 3,000 crore in equities", source=None).variant == "inflow"


@pytest.mark.parametrize(
    "title,event,variant",
    [
        ("Rupee slides 2 paise to settle at 93.60 against US dollar", E.CURRENCY, "weakening"),
        ("Rupee dips 2 paise to 93.65 against US dollar in early trade", E.CURRENCY, "weakening"),
        ("Rupee rebounds as foreign inflows return", E.CURRENCY, "strengthening"),
        ("Corn and soybean futures dip as dollar firms, crude sags", E.CRUDE_OIL, "falling"),
    ],
)
def test_everyday_market_wording_sets_the_variant(clf, title, event, variant):
    found = {f.event: f for f in clf.classify(EventDoc(title))}
    assert found[event].variant == variant


def test_event_fingerprint_covers_suppressors(monkeypatch):
    from dataclasses import replace

    before = events_fingerprint()
    patched = dict(EVENTS)
    patched[E.RBI_MONETARY_POLICY] = replace(EVENTS[E.RBI_MONETARY_POLICY], suppressors=())
    monkeypatch.setattr("app.services.impact.events.EVENTS", patched)
    assert events_fingerprint() != before


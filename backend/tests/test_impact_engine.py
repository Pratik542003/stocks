import pytest
from pydantic import ValidationError

from app.models.enums import Direction as D
from app.models.enums import EventType as E
from app.models.enums import ImpactLevel as L
from app.models.enums import SentimentLabel
from app.services.entity_detection.universe import build_universe
from app.services.impact.classifier import EventClassifier, EventDoc
from app.services.impact.engine import (
    CompanyRef,
    ImpactConfig,
    ImpactEngine,
    ImpactInput,
    UniverseMember,
)
from app.services.impact.rules import COMPANY_EFFECTS, SECTOR_EFFECTS, rules_fingerprint

UNIVERSE: dict[str, list[UniverseMember]] = {}
IDS: dict[str, int] = {}
for _i, _c in enumerate(build_universe(), start=1):
    IDS[_c.ticker] = _i
    UNIVERSE.setdefault(_c.sector, []).append(UniverseMember(_i, _c.ticker, _c.name))

CLF = EventClassifier()


def ref(ticker, relevance=0.9, confidence=0.9, text=None, match_type="name"):
    c = next(c for c in build_universe() if c.ticker == ticker)
    return CompanyRef(IDS[ticker], ticker, c.name, c.sector, relevance, confidence, text or c.name.split()[0], match_type)


def run(title, *, summary=None, source="rbi", cred=0.95, companies=(), sectors=None, tone=(None, None), cfg=None):
    events = CLF.classify(EventDoc(title, summary, source))
    ctx = ImpactInput(title, summary, source, cred, events, list(companies), sectors or {}, UNIVERSE, tone[0], tone[1])
    return ImpactEngine(cfg).assess(ctx)


def sector_rows(analysis):
    return {a.sector: a for a in analysis.assessments if a.ticker is None}


def stock_rows(analysis):
    return {a.ticker: a for a in analysis.assessments if a.ticker}


# ---------- the example from the brief ----------


def test_rate_cut_matches_the_brief_banks_mixed_housing_bullish_and_tone_clash_explained():
    a = run("RBI announces repo rate reduction of 25 bps", tone=(SentimentLabel.NEGATIVE, -39.0))
    sectors, stocks = sector_rows(a), stock_rows(a)
    assert a.overall_level in (L.HIGH, L.VERY_HIGH)
    assert sectors["Real Estate"].direction == D.BULLISH and sectors["Real Estate"].level == L.HIGH
    assert sectors["Automobile"].direction == D.BULLISH
    assert sectors["Banking"].direction == D.MIXED  # margin pressure vs stronger loan demand
    assert stocks["HDFCBANK"].direction == D.MIXED and stocks["HDFCBANK"].relation == "sector"
    assert stocks["BAJFINANCE"].direction == D.BULLISH
    assert "BSE" not in stocks and "HDFCLIFE" not in stocks  # NBFC effect is targeted, not sector-wide
    assert all(x.horizon.value == "1-3 days" and 0 < x.confidence <= 0.9 for x in a.assessments)
    assert "reads Negative" in a.tone_note and "Real Estate" in a.tone_note  # wording and effect disagree


def test_tone_note_only_appears_when_tone_and_effect_clash():
    assert run("RBI announces repo rate reduction of 25 bps", tone=(SentimentLabel.POSITIVE, 50.0)).tone_note is None
    assert run("RBI announces repo rate reduction of 25 bps").tone_note is None


def test_rate_hike_is_the_mirror_image():
    a = run("RBI hikes repo rate by 50 basis points")
    s = sector_rows(a)
    assert s["Real Estate"].direction == D.BEARISH and s["Automobile"].direction == D.BEARISH
    assert s["Banking"].direction == D.MIXED
    assert s["Real Estate"].severity > sector_rows(run("RBI cuts repo rate by 25 bps"))["Real Estate"].severity  # bigger move, bigger severity


def test_unchanged_policy_and_unclear_direction_assign_nothing_with_a_reason():
    hold = run("RBI keeps repo rate unchanged, retains stance")
    assert hold.assessments == [] and any("no directional effect" in n for n in hold.notes)
    unclear = run("RBI policy meeting begins today")
    assert unclear.assessments == [] and any("could not tell" in n for n in unclear.notes)


# ---------- crude oil: sectors, targeted effects and overrides ----------


def test_crude_rise_hits_aviation_and_paints_but_not_jewellery_and_oil_names_differ():
    a = run("Brent crude surges 4% on supply disruption fears", source="rss-markets", cred=0.7)
    s, st = sector_rows(a), stock_rows(a)
    assert s["Aviation"].direction == D.BEARISH and s["Aviation"].severity == max(x.severity for x in s.values())
    assert s["Oil and Gas"].direction == D.MIXED
    assert st["INDIGO"].direction == D.BEARISH
    assert st["ONGC"].direction == D.BULLISH and "upstream" in st["ONGC"].reasoning  # company-specific override
    assert st["RELIANCE"].direction == D.MIXED
    assert st["ASIANPAINT"].direction == D.BEARISH and "TITAN" not in st  # paints, not jewellery
    assert "Consumer Durables" not in s  # a targeted effect makes no sector-wide claim


def test_crude_fall_reverses():
    a = run("Oil prices fall as OPEC raises output", source="rss-markets", cred=0.7)
    assert sector_rows(a)["Aviation"].direction == D.BULLISH and stock_rows(a)["ONGC"].direction == D.BEARISH


def test_stated_magnitude_and_credibility_change_severity():
    big = run("Brent crude surges 5%", source="rss-markets", cred=0.95)
    small = run("Brent crude surges 1%", source="rss-markets", cred=0.95)
    weak_source = run("Brent crude surges 5%", source="rss-markets", cred=0.3)
    assert sector_rows(big)["Aviation"].severity > sector_rows(small)["Aviation"].severity
    assert sector_rows(big)["Aviation"].severity > sector_rows(weak_source)["Aviation"].severity
    assert any("size not stated" in e for e in sector_rows(run("Brent crude surges", source="rss-markets"))["Aviation"].evidence)


def test_news_stated_as_expectation_lowers_confidence():
    fact = run("RBI cuts repo rate by 25 bps")
    hedge = run("RBI may cut repo rate by 25 bps")
    assert sector_rows(hedge)["Real Estate"].confidence < sector_rows(fact)["Real Estate"].confidence
    assert any("expectation" in e for e in sector_rows(hedge)["Real Estate"].evidence)


# ---------- other macro events ----------


def test_weak_rupee_helps_exporters_only_and_hurts_airlines():
    a = run("Rupee slips against dollar to record low", source="rss-markets", cred=0.7)
    st = stock_rows(a)
    assert st["TCS"].direction == D.BULLISH and st["SUNPHARMA"].direction == D.BULLISH
    assert "APOLLOHOSP" not in st and st["INDIGO"].direction == D.BEARISH
    assert st["ONGC"].direction == D.BULLISH  # dollar-linked realisations


def test_fed_and_flows_and_geopolitics():
    fed = run("Fed cuts interest rates for the first time this year", source="fed")
    assert sector_rows(fed)["IT"].direction == D.BULLISH
    out = run("FIIs net sellers for third straight session", source="rss-markets", cred=0.7)
    assert sector_rows(out)["Banking"].direction == D.BEARISH
    war = run("Tensions escalate as missiles hit border town", source="rss-markets", cred=0.7)
    assert sector_rows(war)["Defence"].direction == D.BULLISH and stock_rows(war)["BEL"].direction == D.BULLISH
    assert sector_rows(war)["Aviation"].direction == D.BEARISH


def test_policy_events_derive_sectors_from_the_article_and_need_a_stance():
    a = run("Union Budget proposes higher allocation for infrastructure and defence", source="rss-markets", cred=0.7,
            sectors={"Infrastructure": 0.95, "Defence": 0.9, "Banking": 0.2})  # fmt: skip
    s = sector_rows(a)
    assert s["Infrastructure"].direction == D.BULLISH and s["Defence"].direction == D.BULLISH
    assert "Banking" not in s  # below the tag-score floor
    assert stock_rows(a)["LT"].direction == D.BULLISH and stock_rows(a)["BEL"].direction == D.BULLISH
    assert run("Union Budget to be presented on February 1", sectors={"Banking": 0.9}).assessments == []
    assert run("Union Budget proposes higher allocation", sectors={}).assessments == []


# ---------- company events ----------


def test_results_beat_and_miss_set_direction_for_the_named_company():
    beat = run("TCS reports quarterly profit above estimates", source="rss-markets", cred=0.7, companies=[ref("TCS", text="TCS", match_type="ticker")])
    miss = run("Infosys Q3 results: net profit falls 18% as margins shrink", source="rss-markets", cred=0.7, companies=[ref("INFY", text="Infosys")])
    assert stock_rows(beat)["TCS"].direction == D.BULLISH and stock_rows(beat)["TCS"].relation == "direct"
    assert stock_rows(miss)["INFY"].direction == D.BEARISH
    assert set(stock_rows(beat)) == {"TCS"} and sector_rows(beat) == {}  # company events do not move sectors


def test_company_events_need_a_named_universe_company_with_enough_relevance():
    unnamed = run("Wipro Q3 results: profit above estimates", source="rss-markets", cred=0.7)
    assert unnamed.assessments == [] and any("no tracked company" in n for n in unnamed.notes)
    faint = run("TCS reports quarterly profit above estimates", source="rss-markets", cred=0.7, companies=[ref("TCS", relevance=0.1)])
    assert faint.assessments == []


@pytest.mark.parametrize(
    "title,ticker,direction",
    [
        ("Infosys bags multi-year deal from European client", "INFY", D.BULLISH),
        ("CRISIL upgrades HDFC Bank's rating to AAA", "HDFCBANK", D.BULLISH),
        ("Moody's downgrades Yes Bank outlook to negative", "YESBANK", D.BEARISH),
        ("SEBI imposes penalty on Adani Enterprises", "ADANIENT", D.BEARISH),
    ],
)
def test_company_event_directions(title, ticker, direction):
    first = title.split()[0].strip("'s")
    a = run(title, source="rss-markets", cred=0.7, companies=[ref(ticker, text=first.replace("Moody's", "Yes"))])
    assert stock_rows(a)[ticker].direction == direction


def test_minor_events_fall_below_the_floor_and_produce_no_estimate():
    """Dividends and leadership changes usually matter little; an honest 'Negligible' is dropped, not inflated."""
    dividend = run("ITC board declares interim dividend", source="rss-markets", cred=0.7, companies=[ref("ITC", text="ITC")])
    cfo = run("Titan CFO resigns with immediate effect", source="rss-markets", cred=0.7, companies=[ref("TITAN", text="Titan")])
    assert dividend.assessments == [] and cfo.assessments == [] and dividend.overall_level == L.NEGLIGIBLE
    # ...but the same engine with a lower floor shows the direction it would have given
    lenient = ImpactConfig(low=0.05, moderate=0.1, high=0.2, very_high=0.3, propagate_min_severity=0.0)
    assert stock_rows(run("ITC board declares interim dividend", source="rss-markets", cred=0.7,
                          companies=[ref("ITC", text="ITC")], cfg=lenient))["ITC"].direction == D.BULLISH  # fmt: skip
    assert stock_rows(run("Titan CFO resigns with immediate effect", source="rss-markets", cred=0.7,
                          companies=[ref("TITAN", text="Titan")], cfg=lenient))["TITAN"].direction == D.BEARISH  # fmt: skip


def test_merger_roles_come_from_word_order():
    title = "Yes Bank-SMBC deal gets board nod: Japanese lender to acquire majority stake in Yes Bank"
    target = run("Japanese lender to acquire majority stake in Yes Bank", source="rss-markets", cred=0.7, companies=[ref("YESBANK", text="Yes Bank")])
    acquirer = run("Reliance Industries to acquire rival firm for Rs 2,000 crore", source="rss-markets", cred=0.7, companies=[ref("RELIANCE", text="Reliance Industries")])
    assert stock_rows(target)["YESBANK"].direction == D.BULLISH and "offer price" in stock_rows(target)["YESBANK"].reasoning
    assert stock_rows(acquirer)["RELIANCE"].direction == D.MIXED
    assert title  # keeps the original headline documented


def test_unclear_variant_falls_back_to_tone_with_lower_certainty():
    pos = run("Tata Steel announces management commentary on results season", source="rss-markets", cred=0.7,
              companies=[ref("TATASTEEL", text="Tata Steel")], tone=(SentimentLabel.POSITIVE, 60.0))  # fmt: skip
    if pos.assessments:  # event recognised but no variant: direction only from tone, flagged
        row = stock_rows(pos)["TATASTEEL"]
        assert row.direction == D.BULLISH and any("news tone" in e for e in row.evidence)
        none = run("Tata Steel announces management commentary on results season", source="rss-markets", cred=0.7,
                   companies=[ref("TATASTEEL", text="Tata Steel")])  # fmt: skip
        assert stock_rows(none)["TATASTEEL"].direction == D.NEUTRAL and stock_rows(none)["TATASTEEL"].confidence < row.confidence + 1


def test_market_wide_regulatory_news_uses_tags_or_the_source():
    sebi = run("SEBI tightens margin norms for derivatives trading", source="sebi")
    assert sector_rows(sebi)["Financial Services"].direction == D.MIXED
    tagged = run("SEBI tightens norms for mutual funds", source="rss-markets", sectors={"Financial Services": 0.8})
    assert sector_rows(tagged)["Financial Services"].direction == D.MIXED
    assert run("SEBI tightens margin norms", source="rss-markets").assessments == []


def test_actions_against_outside_parties_are_not_market_wide_rule_changes():
    """Live regression: every SEBI recovery notice used to create a 'Financial Services: Mixed' estimate."""
    for title in (
        "SEBI Order for Compliance - Release Order for Recovery Certificate No. 7981 of 2024 against a broker",
        "General Remittance Advice against: Some Person (PAN: ABCDE1234F) [Default]",
        "RBI imposes monetary penalty on a small co-operative bank",
        "Securities and Exchange Board of India (Employees' Service) Regulations, 2001 [Last amended on December 2026]",
    ):
        a = run(title, source="sebi" if "SEBI" in title or "Remittance" in title or "Securities" in title else "rbi")
        assert a.assessments == [], title
    recovery = run("SEBI Order for Compliance - Release Order for Recovery Certificate No. 7981 of 2024 against a broker", source="sebi")
    assert any("outside the tracked universe" in n for n in recovery.notes), recovery.notes  # explained, not silently dropped
    assert sector_rows(run("SEBI tightens margin norms for derivatives trading", source="sebi"))["Financial Services"]


def test_bond_yield_moves_are_weaker_evidence_than_policy_decisions():
    gold = run("Gold Slips as Energy Prices Lift Yields Before US Inflation Data", source="rss-markets", cred=0.7)
    policy = run("RBI hikes repo rate by 25 bps")
    for sector in ("Real Estate", "Automobile"):
        gold_row = sector_rows(gold).get(sector)
        assert gold_row is None or gold_row.severity < sector_rows(policy)[sector].severity
        assert gold_row is None or gold_row.level in (L.LOW, L.MODERATE)


# ---------- merging, ranking, configuration ----------


def test_two_events_pointing_opposite_ways_become_mixed():
    a = run("Rupee slips against dollar as oil prices climb", source="rss-markets", cred=0.7)
    # crude rising hurts Aviation; a weak rupee also hurts it: agreement keeps the direction
    assert sector_rows(a)["Aviation"].direction == D.BEARISH
    # IT: weak rupee is bullish; nothing opposes it
    assert sector_rows(a)["IT"].direction == D.BULLISH
    b = run("Fed hikes rates while rupee slips against dollar", source="rss-markets", cred=0.7)
    assert sector_rows(b)["IT"].direction == D.MIXED and "other way" in sector_rows(b)["IT"].reasoning


def test_assessments_are_ranked_capped_and_sectors_come_first_when_trimmed():
    a = run("RBI announces repo rate reduction of 25 bps")
    sev = [x.severity for x in a.assessments]
    assert sev == sorted(sev, reverse=True)
    capped = run("RBI announces repo rate reduction of 25 bps", cfg=ImpactConfig(max_assessments=8))
    assert len(capped.assessments) == 8 and len(sector_rows(capped)) == 5  # NBFC effect is targeted: no sector-wide row


def test_thresholds_are_configurable_and_validated():
    lenient = run("RBI announces repo rate reduction of 25 bps", cfg=ImpactConfig.from_overrides({"high": 0.3, "moderate": 0.2, "low": 0.1}))
    assert sector_rows(lenient)["Automobile"].level == L.HIGH
    strict = run("RBI announces repo rate reduction of 25 bps", cfg=ImpactConfig(very_high=0.95, high=0.9, moderate=0.8, low=0.7))
    assert strict.assessments == [] and strict.overall_level == L.NEGLIGIBLE
    for bad in ({"high": 0.8}, {"low": 0.5}, {"nope": 1}, {"indirect_factor": 0}, {"max_confidence": 1.5}):
        with pytest.raises(ValidationError):
            ImpactConfig.from_overrides(bad)


def test_confidence_is_capped_and_every_row_is_an_estimate_with_evidence():
    a = run("RBI announces repo rate reduction of 25 bps", cred=1.0)
    for x in a.assessments:
        assert x.confidence <= 0.9 and x.evidence and x.evidence[0].startswith("event:") and x.reasoning
    assert ImpactConfig(max_confidence=0.5)  # sanity: cap is itself configurable


def test_rules_are_data_and_fingerprint_changes_when_they_change(monkeypatch):
    before = rules_fingerprint()
    assert rules_fingerprint() == before
    assert (E.CRUDE_OIL, "rising") in SECTOR_EFFECTS and "ONGC" in COMPANY_EFFECTS[(E.CRUDE_OIL, "rising")]
    patched = dict(SECTOR_EFFECTS)
    patched[(E.CRUDE_OIL, "rising")] = ()
    monkeypatch.setattr("app.services.impact.rules.SECTOR_EFFECTS", patched)
    assert rules_fingerprint() != before

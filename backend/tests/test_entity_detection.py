import pytest

from app.ml.finbert import ModelUnavailable
from app.models.enums import MentionType
from app.services.entity_detection.catalog import universe_index
from app.services.entity_detection.detector import EntityDetector
from app.services.entity_detection.types import Document, NerSpan


def make(ner=None, semantic=None) -> EntityDetector:
    index, _, descriptions = universe_index()
    return EntityDetector(index, list(descriptions), ner=ner, semantic=semantic)


def tickers(result) -> list[str]:
    return sorted(m.ticker for m in result.companies)


@pytest.fixture(scope="module")
def detector() -> EntityDetector:
    return make()


# ---------- fakes for the optional models ----------


class FakeNer:
    name = "fake/ner"

    def __init__(self, spans_by_text):
        self.spans_by_text = spans_by_text

    def extract(self, texts):
        return [self.spans_by_text.get(t, []) for t in texts]


def span(text_in, needle, label, score=0.99):
    start = text_in.index(needle)
    return NerSpan(label, start, start + len(needle), needle, score)


class FakeSemantic:
    """Pretends to embed: returns fixed similarity for every company/sector."""

    class embedder:  # noqa: N801
        name = "fake/emb"

    def __init__(self, company_sim=0.0, sector_sims=None):
        self.company_sim, self.sector_sims = company_sim, sector_sims or {}

    def score_articles(self, texts):
        index, _, _ = universe_index()
        return [({cid: self.company_sim for cid in index.companies}, dict(self.sector_sims)) for _ in texts]


# ---------- positives ----------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("TCS reports quarterly profit above estimates", ["TCS"]),
        ("Larsen & Toubro secures new orders in infrastructure segment", ["LT"]),
        ("Reliance Industries and HDFC Bank lead Nifty gains", ["HDFCBANK", "RELIANCE"]),
        ("Mahindra & Mahindra unveils new SUV", ["M&M"]),
        ("SBI cuts lending rate", ["SBIN"]),
        ("Infosys wins deal, Wipro misses out", ["INFY"]),  # Wipro is outside the universe
        ("BSE shares surge 8% after record trading volumes", ["BSE"]),
        ("Titan shares rally after Tanishq jewellery sales", ["TITAN"]),
        ("Eternal's Blinkit expands; Zomato app update", ["ETERNAL"]),
        ("Dr. Reddy's Laboratories gets USFDA nod", ["DRREDDY"]),
        ("Bajaj Finserv and Bajaj Finance rise, Bajaj Auto falls", ["BAJAJ-AUTO", "BAJAJFINSV", "BAJFINANCE"]),
    ],
)
def test_companies_in_the_universe_are_found(detector, text, expected):
    assert tickers(detector.detect(Document(text))) == expected


def test_former_name_maps_to_current_company_with_lower_confidence(detector):
    result = detector.detect(Document("Tata Motors reports strong monthly passenger vehicle sales"))
    (m,) = result.companies
    assert m.ticker == "TMPV" and m.match_type == MentionType.FORMER_NAME and m.confidence == 0.7
    assert m.relevance <= m.confidence


def test_subsidiary_brand_and_group_mentions_are_typed(detector):
    assert detector.detect(Document("Jio Platforms plans IPO")).companies[0].match_type == MentionType.SUBSIDIARY
    assert detector.detect(Document("Royal Enfield sales hit record")).companies[0].ticker == "EICHERMOT"
    group = detector.detect(Document("Tata Group to invest in chips"))
    assert tickers(group) == ["TATACONSUM", "TATASTEEL", "TCS", "TMPV"]
    assert all(m.match_type == MentionType.GROUP and m.confidence == 0.5 for m in group.companies)
    assert group.sectors == []  # a group mention says nothing reliable about one sector


def test_company_in_several_indices_is_one_mention_counted(detector):
    result = detector.detect(Document("HDFC Bank profit rises", "HDFC Bank said HDFCBANK shares gained."))
    (m,) = result.companies
    assert m.ticker == "HDFCBANK" and m.count == 3 and m.in_title


# ---------- false-positive guards ----------


@pytest.mark.parametrize(
    "text",
    [
        "Lt Governor inaugurates new metro line extension",  # rank, not the ticker LT
        "Lt. Gen. Sharma visits border posts",
        "Reliance on imports rises as crude climbs",
        "Trent Alexander-Arnold signs contract extension",
        "Eternal flame lit at memorial; Indigo dye prices rise",
        "Titan submarine search ends after debris found",
        "BSE Sensex jumps 400 points as banks rally",
        "SBI Cards reports festive spending surge",
        "ITC Hotels announces new property",
        "the titan of industry retired",
        "ITC is mentioned in passing here",
    ],
)
def test_false_positives_are_rejected_with_a_reason(detector, text):
    result = detector.detect(Document(text))
    assert result.companies == [], [(m.ticker, m.evidence) for m in result.companies]
    assert result.rejected and all(r.reason for r in result.rejected)


def test_case_rules_for_tickers(detector):
    assert tickers(detector.detect(Document("LT shares rise after order win"))) == ["LT"]
    rejected = detector.detect(Document("Lt Governor inaugurates new metro line extension")).rejected
    assert "case mismatch" in rejected[0].reason


def test_all_caps_headlines_cannot_use_casing_so_ambiguous_names_need_context(detector):
    assert detector.detect(Document("LT GOVERNOR INAUGURATES NEW METRO LINE EXTENSION")).companies == []
    assert tickers(detector.detect(Document("LT SHARES RISE AFTER ORDER WIN IN Q3"))) == ["LT"]


def test_exchange_prefix_or_full_name_corroborates_ambiguous_tickers(detector):
    assert tickers(detector.detect(Document("(NSE: ITC) announces plans"))) == ["ITC"]
    both = detector.detect(Document("ITC Limited plans exit; ITC to rejig"))
    assert tickers(both) == ["ITC"]  # the unambiguous full name vouches for the short form


def test_blockers_are_overridden_by_strong_evidence(detector):
    # "BSE" next to "Sensex" is the index, but a full-name mention makes the company reading valid.
    assert tickers(detector.detect(Document("BSE Ltd shares fall as BSE Sensex slips"))) == ["BSE"]


# Regressions found by reviewing detections on live articles.


@pytest.mark.parametrize(
    "title,summary",
    [
        ("SEBI Order for Compliance - Recovery Certificate No. 7981 of 2024", "in the matter of Dealing in Illiquid Stock Options at BSE."),
        ("Stock Market Highlights: Nifty ends lower as BSE turnover falls", None),
        ("Shares traded on BSE and NSE ended mixed on Thursday", None),
    ],
)
def test_exchange_as_venue_or_market_wide_context_is_not_the_company(title, summary):
    high_similarity = make(semantic=FakeSemantic(company_sim=0.9))  # semantic must not rescue it
    assert high_similarity.detect(Document(title, summary)).companies == []


def test_exchange_company_needs_company_specific_words_beside_it(detector):
    assert tickers(detector.detect(Document("Motilal Oswal raises earnings estimates for BSE"))) == ["BSE"]
    assert tickers(detector.detect(Document("BSE shares surge 8% after record volumes"))) == ["BSE"]
    # "NSE, BSE" must not count as an exchange prefix for BSE (BSE is itself an exchange)
    assert detector.detect(Document("Brokers upgrade NSE, BSE")).companies == []


def test_near_match_needs_the_distinctive_part_of_a_name_not_generic_words():
    text = "Small Finance Banks get new digital banking rules"
    det = make(ner=FakeNer({text: [span(text, "Small Finance Banks", "ORG")]}))
    assert det.detect(Document(text)).companies == []  # a category, not AU Small Finance Bank
    typo = "Punjab Nationl Bank cuts rates"
    typo_det = make(ner=FakeNer({typo: [span(typo, "Punjab Nationl Bank", "ORG")]}))
    assert tickers(typo_det.detect(Document(typo))) == ["PNB"]


# ---------- NER and semantic evidence (fakes) ----------


def test_ner_organisation_tag_is_not_enough_on_its_own():
    text = "Titan submarine search ends"
    det = make(ner=FakeNer({text: [span(text, "Titan", "ORG")]}))
    assert det.detect(Document(text)).companies == []


def test_ner_organisation_tag_supports_an_existing_cue_and_person_tag_vetoes():
    text = "Trent shares jump on results"
    assert tickers(make().detect(Document(text))) == ["TRENT"]  # cue words: shares, results
    org = make(ner=FakeNer({text: [span(text, "Trent", "ORG")]})).detect(Document(text)).companies[0]
    assert any("organisation" in e for e in org.evidence)
    person = make(ner=FakeNer({text: [span(text, "Trent", "PER")]})).detect(Document(text))
    assert person.companies == [] and "PER" in person.rejected[0].reason


def test_semantic_similarity_can_vouch_for_an_ambiguous_name():
    text = "Titan reports strong festive demand for watches and jewellery"
    assert make().detect(Document(text)).companies == []  # no cue words, no semantic model
    accepted = make(semantic=FakeSemantic(company_sim=0.6)).detect(Document(text))
    assert tickers(accepted) == ["TITAN"] and "semantic" in accepted.companies[0].evidence[0]
    assert make(semantic=FakeSemantic(company_sim=0.2)).detect(Document(text)).companies == []


def test_ner_organisation_resolves_a_misspelled_company_by_near_match():
    text = "Tata Consultancy Service Ltd wins contract"
    det = make(ner=FakeNer({text: [span(text, "Tata Consultancy Service Ltd", "ORG")]}))
    (m,) = det.detect(Document(text)).companies
    assert m.ticker == "TCS" and m.match_type == MentionType.FUZZY_NAME and m.confidence == 0.65
    unrelated = "Quantum Widgets Ltd wins contract"
    assert make(ner=FakeNer({unrelated: [span(unrelated, "Quantum Widgets Ltd", "ORG")]})).detect(
        Document(unrelated)
    ).companies == []


# ---------- relevance ----------


def test_relevance_prefers_title_mentions_and_dilutes_list_stories(detector):
    in_title = detector.detect(Document("Infosys wins deal")).companies[0]
    in_summary = detector.detect(Document("IT firm wins deal", "Infosys said the deal is large.")).companies[0]
    assert in_title.relevance > in_summary.relevance and in_title.in_title and not in_summary.in_title

    crowd = detector.detect(Document("Top gainers: TCS, Infosys, HCL Technologies, Tech Mahindra, Wipro, ITC Limited"))
    assert len(crowd.companies) == 5
    assert all(m.relevance < in_title.relevance for m in crowd.companies)
    assert all(0 <= m.relevance <= 1 and 0 <= m.confidence <= 1 for m in crowd.companies)


# ---------- sectors ----------


def test_sector_keywords_and_precision_choices(detector):
    names = lambda text: {s.sector for s in detector.detect(Document(text)).sectors}  # noqa: E731
    assert "Oil and Gas" in names("Brent crude surges on supply disruption fears")
    assert "Aviation" in names("Airlines hit as jet fuel climbs")
    assert "Banking" in names("PSU banks lead gains on credit growth")
    assert names("Bank of England holds rates") == set()  # bare "bank" is not a sector signal
    assert names("Union Budget proposes higher allocation for infrastructure and defence") >= {"Infrastructure", "Defence"}
    assert names("Lt Governor inaugurates new metro line extension") == set()


def test_sector_from_company_and_combined_sources(detector):
    only_company = detector.detect(Document("TCS reports quarterly profit above estimates"))
    assert [(s.sector, s.sources) for s in only_company.sectors] == [("IT", ["company"])]
    combined = detector.detect(Document("Infosys wins IT services deal"))
    tag = next(s for s in combined.sectors if s.sector == "IT")
    assert tag.sources == ["company", "keyword"] and tag.score > only_company.sectors[0].score - 0.2
    assert all(0 < s.score <= 0.95 for s in combined.sectors) and len(combined.sectors) <= 5


def test_semantic_sector_signal_needs_to_clear_the_floor():
    text = "Quarterly numbers look healthy"  # no sector keywords, so only the semantic signal can fire
    low = make(semantic=FakeSemantic(sector_sims={"Banking": 0.25})).detect(Document(text))
    high = make(semantic=FakeSemantic(sector_sims={"Banking": 0.48})).detect(Document(text))
    assert low.sectors == [] and high.sectors[0].sector == "Banking" and high.sectors[0].sources == ["semantic"]


# ---------- plumbing ----------


def test_detect_many_matches_detect_and_version_reflects_capabilities(detector):
    docs = [Document("TCS profit up"), Document("Lt Governor inaugurates metro"), Document("nothing here")]
    assert [tickers(r) for r in detector.detect_many(docs)] == [tickers(detector.detect(d)) for d in docs]
    assert detector.detect_many([]) == []
    assert detector.version.endswith(".nolm.nosem")
    with_models = make(ner=FakeNer({}), semantic=FakeSemantic())
    assert with_models.version.endswith(".ner.emb") and with_models.version != detector.version


def test_warm_up_degrades_or_raises_depending_on_strictness():
    class Broken(FakeNer):
        def extract(self, texts):
            raise ModelUnavailable("weights missing")

    soft = make(ner=Broken({}))
    soft.warm_up(strict=False)
    assert soft.ner is None and soft.version.endswith(".nolm.nosem")
    with pytest.raises(ModelUnavailable):
        make(ner=Broken({})).warm_up(strict=True)

import pytest
from sqlalchemy import select

from app.database.seed import seed_reference_data
from app.models import Company, CompanyAlias, Sector
from app.services.entity_detection.normalize import normalize_alias
from app.services.entity_detection.universe import (
    EXTRA_SECTORS,
    SECTOR_DESCRIPTIONS,
    build_universe,
)
from app.services.entity_detection.universe_snapshot import UNIVERSE
from app.services.entity_detection.universe_source import (
    UniverseError,
    merge_universe,
    parse_nse_csv,
    parse_sensex_api_json,
    parse_sensex_csv,
    parse_sensex_wikitext,
    render_snapshot,
)

# ---------- source parsing and the one-company-once rule ----------

NSE_HEADER = "Company Name,Industry,Symbol,Series,ISIN Code\n"


def _nse_csv(rows):
    return NSE_HEADER + "".join(f"{n},{ind},{sym},EQ,{isin}\n" for sym, n, ind, isin in rows)


def _fifty(extra_symbol="HDFCBANK"):
    rows = [(f"S{i:02d}", f"Company {i} Ltd.", "Services", f"INE{i:09d}") for i in range(49)]
    rows.append((extra_symbol, "HDFC Bank Ltd.", "Financial Services", "INE040A01034"))
    return rows


def _sensex(symbols):
    return parse_sensex_csv("Symbol,BSE Code\n" + "".join(f"{s},{500000 + i}\n" for i, s in enumerate(symbols)))


def test_universe_counts_overlapping_companies_once():
    nifty50 = parse_nse_csv(_nse_csv(_fifty()))
    bank = parse_nse_csv(_nse_csv([("HDFCBANK", "HDFC Bank Ltd.", "Financial Services", "INE040A01034"),
                                   ("PNB", "Punjab National Bank", "Financial Services", "INE160A01022")]))  # fmt: skip
    sensex = _sensex(["HDFCBANK", *[f"S{i:02d}" for i in range(29)]])
    universe = merge_universe(nifty50, bank, sensex)
    assert len(universe) == 51  # 50 + PNB; HDFCBANK appears in all three indices but once here
    hdfc = next(e for e in universe if e.symbol == "HDFCBANK")
    assert hdfc.indices == ("NIFTY50", "NIFTYBANK", "SENSEX") and hdfc.bse_code == "500000"
    assert next(e for e in universe if e.symbol == "PNB").indices == ("NIFTYBANK",)


def test_merge_rejects_unknown_sensex_symbol_and_wrong_counts():
    nifty50 = parse_nse_csv(_nse_csv(_fifty()))
    with pytest.raises(UniverseError, match="NOTINNSE"):
        merge_universe(nifty50, [], _sensex(["NOTINNSE", *[f"S{i:02d}" for i in range(29)]]))
    with pytest.raises(UniverseError, match="expected 50"):
        merge_universe(nifty50[:10], [], _sensex(["HDFCBANK"] * 30))
    with pytest.raises(UniverseError, match="expected 30"):
        merge_universe(nifty50, [], _sensex(["HDFCBANK"] * 3))


def test_parse_nse_csv_rejects_changed_layout():
    with pytest.raises(UniverseError, match="layout"):
        parse_nse_csv("Name,Ticker\nA,B\n")


WIKI = """==Current==

{| class="wikitable sortable" id="constituents"
!Company
!Symbol
![[Ticker symbol|Ticker]]
!Industry
!Entry date
|-
![[Asian Paints]]
|ASIANPAINT.BO
|500820
|[[Consumer Durables]]
|21 December 2015<ref name=":2">{{Cite web|url=x}}</ref>
|-
![[Axis Bank]]
|AXISBANK.BO
|532215
|[[Bank]]s
|23 December 2013
|}
==Other=="""


def test_parse_sensex_wikitext_and_api_envelope():
    rows = parse_sensex_wikitext(WIKI)
    assert [(r.symbol, r.bse_code, r.name) for r in rows] == [
        ("ASIANPAINT", "500820", "Asian Paints"), ("AXISBANK", "532215", "Axis Bank"),
    ]  # fmt: skip
    import json

    assert parse_sensex_api_json(json.dumps({"parse": {"wikitext": WIKI}}))[0].symbol == "ASIANPAINT"
    with pytest.raises(UniverseError):
        parse_sensex_api_json("{}")
    with pytest.raises(UniverseError, match="Current"):
        parse_sensex_wikitext("no table here")


def test_render_snapshot_roundtrips_as_python():
    universe = merge_universe(
        parse_nse_csv(_nse_csv(_fifty())), [], _sensex(["HDFCBANK", *[f"S{i:02d}" for i in range(29)]])
    )
    namespace: dict = {}
    exec(render_snapshot(universe, "2026-01-01"), namespace)  # generated source must be valid Python
    assert len(namespace["UNIVERSE"]) == 50 and namespace["UNIVERSE_AS_OF"] == "2026-01-01"


# ---------- the bundled snapshot and its enrichment ----------


def test_bundled_universe_is_nifty50_plus_bank_plus_sensex_deduplicated():
    symbols = [row[0] for row in UNIVERSE]
    assert len(symbols) == len(set(symbols)) == 59
    by_index = {i: {r[0] for r in UNIVERSE if i in r[5]} for i in ("NIFTY50", "NIFTYBANK", "SENSEX")}
    assert len(by_index["NIFTY50"]) == 50 and len(by_index["NIFTYBANK"]) == 14 and len(by_index["SENSEX"]) == 30
    assert set(symbols) == by_index["NIFTY50"] | by_index["NIFTYBANK"] | by_index["SENSEX"]
    assert {"HDFCBANK", "ICICIBANK", "SBIN", "AXISBANK", "KOTAKBANK"} <= by_index["NIFTY50"] & by_index["NIFTYBANK"]
    assert all(row[2].startswith("IN") and len(row[2]) == 12 for row in UNIVERSE)  # ISINs


def test_every_company_has_a_known_sector_and_sensible_aliases():
    sectors = set(SECTOR_DESCRIPTIONS)
    expected = {"HDFCBANK": "Banking", "TCS": "IT", "BEL": "Defence", "INDIGO": "Aviation",
                "ASIANPAINT": "Consumer Durables", "BAJFINANCE": "Financial Services",
                "COALINDIA": "Energy", "RELIANCE": "Oil and Gas", "SUNPHARMA": "Pharma",
                "TMPV": "Automobile", "ULTRACEMCO": "Cement & Construction Materials"}  # fmt: skip
    for c in build_universe():
        assert c.sector in sectors, c.ticker
        keys = [normalize_alias(a) for a, _, _ in c.aliases]
        assert len(keys) == len(set(keys)) and all(keys), c.ticker
        assert any(normalize_alias(c.name.rstrip(".")) == k for k in keys)  # full NSE name is an alias
        if c.ticker in expected:
            assert c.sector == expected[c.ticker], c.ticker
    assert set(EXTRA_SECTORS) <= sectors
    assert all(c.in_niftybank == (c.sector == "Banking") for c in build_universe())


def test_ambiguous_names_are_flagged():
    flags = {(c.ticker, a): amb for c in build_universe() for a, _, amb in c.aliases}
    for key in [("TRENT", "Trent"), ("TITAN", "Titan"), ("ETERNAL", "Eternal"), ("ITC", "ITC"),
                ("LT", "LT"), ("LT", "L&T"), ("BSE", "BSE"), ("RELIANCE", "Reliance")]:  # fmt: skip
        assert flags[key] is True, key
    assert flags[("TCS", "TCS")] is False and flags[("HDFCBANK", "HDFC Bank")] is False


# ---------- seeding the universe ----------


async def test_seeding_loads_59_companies_once_and_deactivates_departed_ones(session):
    session.add(Company(ticker="TATAMOTORS", name="Tata Motors Limited", is_active=True, in_nifty50=True))
    await session.flush()

    first = await seed_reference_data(session)
    assert first["companies"] == 59 and first["companies_deactivated"] == 1
    again = await seed_reference_data(session)
    assert again["companies"] == 0 and again["aliases"] == 0 and again["companies_deactivated"] == 0

    active = (await session.scalars(select(Company).where(Company.is_active.is_(True)))).all()
    assert len(active) == 59
    legacy = (await session.scalars(select(Company).where(Company.ticker == "TATAMOTORS"))).one()
    assert legacy.is_active is False and not legacy.in_nifty50

    hdfc = next(c for c in active if c.ticker == "HDFCBANK")
    assert (hdfc.in_nifty50, hdfc.in_niftybank, hdfc.in_sensex) == (True, True, True)
    assert hdfc.sector.name == "Banking" and hdfc.bse_code == "500180" and hdfc.isin
    assert len((await session.scalars(select(Sector))).all()) == 19
    ambiguous = (await session.scalars(select(CompanyAlias).where(CompanyAlias.is_ambiguous.is_(True)))).all()
    assert len(ambiguous) >= 8

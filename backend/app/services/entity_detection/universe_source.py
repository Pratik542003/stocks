"""Parsing and merging of the index constituent sources that define the tracked universe.

Universe = NIFTY 50 + NIFTY Bank + SENSEX, each company listed once.

Sources:
  NIFTY 50 / NIFTY Bank: NSE Indices constituent CSVs (official; include ISIN and industry).
  SENSEX: the BSE website blocks automated access, so the list is read from Wikipedia's
          "List of BSE SENSEX companies" through the MediaWiki API (secondary source; verify
          against BSE) or from a CSV you download yourself (--sensex-csv).
"""

import csv
import io
import json
import re
from dataclasses import dataclass

NSE_URLS = {
    "NIFTY50": "https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
    "NIFTYBANK": "https://archives.nseindia.com/content/indices/ind_niftybanklist.csv",
}
SENSEX_API_URL = (
    "https://en.wikipedia.org/w/api.php?action=parse&page=List_of_BSE_SENSEX_companies"
    "&prop=wikitext&format=json&formatversion=2"
)
EXPECTED_COUNTS = {"NIFTY50": 50, "SENSEX": 30}
INDEX_ORDER = ("NIFTY50", "NIFTYBANK", "SENSEX")


class UniverseError(Exception):
    pass


@dataclass(frozen=True)
class UniverseEntry:
    symbol: str  # NSE symbol
    name: str
    isin: str
    nse_industry: str
    bse_code: str | None
    indices: tuple[str, ...]


@dataclass(frozen=True)
class SensexRow:
    symbol: str  # NSE-style symbol (the Yahoo ".BO" suffix removed)
    bse_code: str
    name: str


def parse_nse_csv(text: str) -> list[dict[str, str]]:
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    required = {"Company Name", "Industry", "Symbol", "ISIN Code"}
    if not rows or not required <= set(rows[0]):
        raise UniverseError("unexpected NSE CSV layout; expected columns " + ", ".join(sorted(required)))
    return [{k: (v or "").strip() for k, v in row.items()} for row in rows]


_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]")


def parse_sensex_wikitext(wikitext: str) -> list[SensexRow]:
    """Read the 'Current' constituents table (columns: company, symbol, BSE code, ...)."""
    start = wikitext.find("==Current==")
    if start < 0:
        raise UniverseError("SENSEX page layout changed: no '==Current==' section")
    section = wikitext[start:]
    section = section[: section.find("\n|}")] if "\n|}" in section else section
    rows: list[SensexRow] = []
    for block in section.split("\n|-")[1:]:
        lines = [line for line in block.strip().split("\n") if line.strip()]
        if len(lines) < 3:
            continue
        name = _LINK.sub(r"\1", lines[0].lstrip("!")).strip()
        symbol = lines[1].lstrip("|").strip().removesuffix(".BO")
        code = lines[2].lstrip("|").strip()
        if not symbol or not code.isdigit():
            raise UniverseError(f"could not parse SENSEX row for {name!r}")
        rows.append(SensexRow(symbol, code, name))
    return rows


def parse_sensex_api_json(payload: str) -> list[SensexRow]:
    try:
        wikitext = json.loads(payload)["parse"]["wikitext"]
    except (KeyError, ValueError) as exc:
        raise UniverseError("unexpected MediaWiki API response") from exc
    return parse_sensex_wikitext(wikitext)


def parse_sensex_csv(text: str) -> list[SensexRow]:
    """CSV with columns Symbol and 'BSE Code' (optionally 'Company Name')."""
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows or "Symbol" not in rows[0]:
        raise UniverseError("SENSEX CSV needs a 'Symbol' column (NSE symbol)")
    return [
        SensexRow(r["Symbol"].strip(), (r.get("BSE Code") or "").strip(), (r.get("Company Name") or "").strip())
        for r in rows
        if r.get("Symbol", "").strip()
    ]


def merge_universe(
    nifty50: list[dict[str, str]], niftybank: list[dict[str, str]], sensex: list[SensexRow]
) -> list[UniverseEntry]:
    """One entry per company, however many indices it belongs to."""
    if len(nifty50) != EXPECTED_COUNTS["NIFTY50"]:
        raise UniverseError(f"expected 50 NIFTY 50 rows, got {len(nifty50)}")
    if len(sensex) != EXPECTED_COUNTS["SENSEX"]:
        raise UniverseError(f"expected 30 SENSEX rows, got {len(sensex)}")

    base: dict[str, dict[str, str]] = {}
    membership: dict[str, set[str]] = {}
    for index, rows in (("NIFTY50", nifty50), ("NIFTYBANK", niftybank)):
        for row in rows:
            base.setdefault(row["Symbol"], row)
            membership.setdefault(row["Symbol"], set()).add(index)

    bse_codes: dict[str, str] = {}
    missing = []
    for row in sensex:
        if row.symbol not in base:
            missing.append(row.symbol)
            continue
        membership[row.symbol].add("SENSEX")
        bse_codes[row.symbol] = row.bse_code
    if missing:
        raise UniverseError(
            f"SENSEX symbols not in NIFTY 50 / NIFTY Bank: {missing}. Add their NSE details "
            "manually (ISIN, industry) before regenerating the snapshot."
        )

    return [
        UniverseEntry(
            symbol=symbol,
            name=row["Company Name"],
            isin=row["ISIN Code"],
            nse_industry=row["Industry"],
            bse_code=bse_codes.get(symbol) or None,
            indices=tuple(i for i in INDEX_ORDER if i in membership[symbol]),
        )
        for symbol, row in base.items()
    ]


def render_snapshot(entries: list[UniverseEntry], as_of: str) -> str:
    lines = [
        '"""GENERATED by `python -m scripts.refresh_universe`. Do not edit by hand.',
        "",
        "Tracked universe: NIFTY 50 + NIFTY Bank + SENSEX, each company once.",
        "NIFTY 50 / NIFTY Bank: NSE Indices constituent files. SENSEX: Wikipedia 'List of BSE SENSEX",
        "companies' (BSE blocks automated access); verify against BSE before relying on it.",
        '"""',
        "",
        f'UNIVERSE_AS_OF = "{as_of}"',
        "",
        "# (NSE symbol, company name, ISIN, NSE industry, BSE scrip code or None, indices)",
        "UNIVERSE: list[tuple[str, str, str, str, str | None, tuple[str, ...]]] = [",
    ]
    for e in entries:
        lines.append(
            f"    ({e.symbol!r}, {e.name!r}, {e.isin!r}, {e.nse_industry!r}, {e.bse_code!r}, {e.indices!r}),"
        )
    lines += ["]", ""]
    return "\n".join(lines)

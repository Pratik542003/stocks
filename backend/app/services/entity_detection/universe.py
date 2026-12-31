"""Turns the raw index snapshot into companies with sectors, aliases and semantic profiles.

Everything here is a hand-curated *mapping* layered on the factual snapshot. Change it freely;
re-run `python -m scripts.seed_reference_data` and the entity detector's version updates.
"""

import re
from dataclasses import dataclass, field

from app.models.enums import AliasType
from app.services.entity_detection.normalize import normalize_alias
from app.services.entity_detection.universe_snapshot import UNIVERSE, UNIVERSE_AS_OF

N, T, A, B, S, F, G = (
    AliasType.NAME, AliasType.TICKER, AliasType.ABBREVIATION, AliasType.BRAND,
    AliasType.SUBSIDIARY, AliasType.FORMER_NAME, AliasType.GROUP,
)  # fmt: skip

# The 16 sectors from the project brief, then three extras needed because some index members
# (paints, jewellery, restaurants/retail, cement) fit none of the 16.
EXTRA_SECTORS = ("Consumer Durables", "Consumer Services & Retail", "Cement & Construction Materials")

SECTOR_DESCRIPTIONS: dict[str, str] = {
    "Banking": "banks, lenders, loans, deposits, net interest margin, asset quality, NPAs, credit growth",
    "IT": "information technology services, software exports, IT outsourcing, deal wins, digital transformation, clients in the US and Europe",
    "Pharma": "pharmaceutical drugs, generics, USFDA approvals, hospitals, healthcare services, clinical trials",
    "Automobile": "cars, passenger vehicles, two-wheelers, tractors, auto sales volumes, electric vehicles, auto components",
    "FMCG": "fast moving consumer goods, packaged foods, household products, rural demand, cigarettes, consumer staples",
    "Energy": "electricity generation, power utilities, coal, thermal power, power transmission",
    "Oil and Gas": "crude oil, natural gas, refining, petrochemicals, oil marketing companies, fuel prices, OPEC",
    "Metals": "steel, aluminium, copper, iron ore, mining, metal prices, commodity cycle",
    "Defence": "defence manufacturing, military equipment, defence orders, aerospace, missiles, radars",
    "Infrastructure": "infrastructure projects, construction, roads, ports, airports, engineering and capital goods orders",
    "Real Estate": "housing, real estate developers, property sales, home loans, residential demand",
    "Telecom": "telecom operators, mobile subscribers, spectrum, tariffs, 5G, ARPU",
    "Chemicals": "specialty chemicals, agrochemicals, chemical exports, petrochemical inputs",
    "Aviation": "airlines, air passenger traffic, aircraft, airports, jet fuel costs",
    "Renewable Energy": "solar, wind, green hydrogen, renewable power capacity, clean energy",
    "Financial Services": "non-banking finance companies, insurance, asset management, stock exchanges, brokerages, capital markets",
    "Consumer Durables": "paints, jewellery, watches, home appliances, consumer durables demand",
    "Consumer Services & Retail": "retail stores, fashion retail, food delivery, quick commerce, restaurants, e-commerce",
    "Cement & Construction Materials": "cement, construction materials, building products, cement prices and volumes",
}

INDUSTRY_TO_SECTOR = {
    "Information Technology": "IT",
    "Healthcare": "Pharma",
    "Automobile and Auto Components": "Automobile",
    "Fast Moving Consumer Goods": "FMCG",
    "Oil Gas & Consumable Fuels": "Oil and Gas",
    "Power": "Energy",
    "Metals & Mining": "Metals",
    "Telecommunication": "Telecom",
    "Construction": "Infrastructure",
    "Services": "Infrastructure",
    "Construction Materials": "Cement & Construction Materials",
    "Consumer Durables": "Consumer Durables",
    "Consumer Services": "Consumer Services & Retail",
    "Capital Goods": "Infrastructure",
    "Financial Services": "Financial Services",
}

# Where NSE's coarse industry would mislead sector-impact reasoning.
TICKER_SECTOR_OVERRIDES = {
    "ADANIENT": "Infrastructure",  # diversified: airports, roads, mining, energy incubator
    "COALINDIA": "Energy",
    "BEL": "Defence",
    "INDIGO": "Aviation",
    "ADANIPORTS": "Infrastructure",
}
BANK_INDEX = "NIFTYBANK"  # members of this index are classified Banking

# ticker -> [(alias, type, is_ambiguous)]. Names derived from the NSE company name are added
# automatically; list only extras. Ambiguous aliases are never accepted without context.
CURATED_ALIASES: dict[str, list[tuple[str, AliasType, bool]]] = {
    "RELIANCE": [("Reliance Industries", N, False), ("Reliance", N, True), ("RIL", A, True),
                 ("Jio Platforms", S, False), ("Reliance Retail", S, False), ("Reliance Jio", S, False)],
    "TCS": [("Tata Consultancy Services", N, False), ("TCS", T, False)],
    "INFY": [("Infosys", N, False), ("INFY", T, False)],
    "HDFCBANK": [("HDFC Bank", N, False), ("HDFCBANK", T, False)],
    "ICICIBANK": [("ICICI Bank", N, False), ("ICICIBANK", T, False)],
    "SBIN": [("State Bank of India", N, False), ("SBI", A, False), ("SBIN", T, False)],
    "AXISBANK": [("Axis Bank", N, False), ("AXISBANK", T, False)],
    "KOTAKBANK": [("Kotak Mahindra Bank", N, False), ("Kotak Bank", N, False), ("KOTAKBANK", T, False)],
    "INDUSINDBK": [("IndusInd Bank", N, False), ("INDUSINDBK", T, False)],
    "AUBANK": [("AU Small Finance Bank", N, False), ("AU Bank", N, False)],
    "BANKBARODA": [("Bank of Baroda", N, False), ("BoB", A, True)],
    "CANBK": [("Canara Bank", N, False)],
    "PNB": [("Punjab National Bank", N, False), ("PNB", T, False)],
    "UNIONBANK": [("Union Bank of India", N, False)],
    "FEDERALBNK": [("Federal Bank", N, False)],
    "IDFCFIRSTB": [("IDFC First Bank", N, False), ("IDFC First", N, False)],
    "YESBANK": [("Yes Bank", N, False)],
    "HINDUNILVR": [("Hindustan Unilever", N, False), ("HUL", A, True)],
    "ITC": [("ITC Limited", N, False), ("ITC", T, True)],
    "NESTLEIND": [("Nestle India", N, False)],
    "TATACONSUM": [("Tata Consumer Products", N, False), ("Tata Consumer", N, False)],
    "BHARTIARTL": [("Bharti Airtel", N, False), ("Airtel", B, False)],
    "LT": [("Larsen & Toubro", N, False), ("Larsen and Toubro", N, False), ("L&T", A, True), ("LT", T, True)],
    "M&M": [("Mahindra & Mahindra", N, False), ("Mahindra and Mahindra", N, False), ("M&M", T, True)],
    "MARUTI": [("Maruti Suzuki", N, False), ("Maruti Suzuki India", N, False)],
    "BAJAJ-AUTO": [("Bajaj Auto", N, False)],
    "EICHERMOT": [("Eicher Motors", N, False), ("Royal Enfield", B, False)],
    "TMPV": [("Tata Motors Passenger Vehicles", N, False), ("Tata Motors", F, False),
             ("TATAMOTORS", F, False), ("Jaguar Land Rover", S, False), ("JLR", S, True)],
    "HCLTECH": [("HCL Technologies", N, False), ("HCLTech", N, False)],
    "TECHM": [("Tech Mahindra", N, False)],
    "SUNPHARMA": [("Sun Pharmaceutical Industries", N, False), ("Sun Pharma", N, False)],
    "CIPLA": [("Cipla", N, False)],
    "DRREDDY": [("Dr. Reddy's Laboratories", N, False), ("Dr Reddy's", N, False), ("Dr Reddys", N, False)],
    "APOLLOHOSP": [("Apollo Hospitals", N, False)],
    "MAXHEALTH": [("Max Healthcare", N, False)],
    "TATASTEEL": [("Tata Steel", N, False)],
    "JSWSTEEL": [("JSW Steel", N, False)],
    "HINDALCO": [("Hindalco Industries", N, False), ("Hindalco", N, False), ("Novelis", S, False)],
    "COALINDIA": [("Coal India", N, False)],
    "ONGC": [("Oil and Natural Gas Corporation", N, False), ("ONGC", T, False)],
    "NTPC": [("NTPC", T, False), ("NTPC Limited", N, False)],
    "POWERGRID": [("Power Grid Corporation of India", N, False), ("Power Grid", N, False)],
    "ULTRACEMCO": [("UltraTech Cement", N, False)],
    "GRASIM": [("Grasim Industries", N, False)],
    "ASIANPAINT": [("Asian Paints", N, False)],
    "TITAN": [("Titan Company", N, False), ("Titan", N, True), ("Tanishq", B, False)],
    "TRENT": [("Trent", N, True), ("Trent Limited", N, False), ("Westside", B, True), ("Zudio", B, False)],
    "ETERNAL": [("Eternal", N, True), ("Eternal Limited", N, False), ("Zomato", F, False), ("Blinkit", S, False)],
    "INDIGO": [("InterGlobe Aviation", N, False), ("IndiGo", B, True), ("INDIGO", T, True)],
    "BEL": [("Bharat Electronics", N, False), ("BEL", T, True)],
    "BSE": [("BSE Ltd", N, False), ("BSE Limited", N, False), ("BSE", T, True)],
    "ADANIENT": [("Adani Enterprises", N, False)],
    "ADANIPORTS": [("Adani Ports", N, False), ("Adani Ports and Special Economic Zone", N, False)],
    "BAJFINANCE": [("Bajaj Finance", N, False)],
    "BAJAJFINSV": [("Bajaj Finserv", N, False)],
    "HDFCLIFE": [("HDFC Life Insurance", N, False), ("HDFC Life", N, False)],
    "SBILIFE": [("SBI Life Insurance", N, False), ("SBI Life", N, False)],
    "SHRIRAMFIN": [("Shriram Finance", N, False)],
    "JIOFIN": [("Jio Financial Services", N, False), ("Jio Financial", N, False)],
}  # fmt: skip

# A group name refers to several companies; it counts only weakly for each.
GROUP_ALIASES: dict[str, list[str]] = {
    "Tata Group": ["TCS", "TMPV", "TATASTEEL", "TATACONSUM"],
    "Adani Group": ["ADANIENT", "ADANIPORTS"],
    "Mahindra Group": ["M&M", "TECHM"],
    "Bajaj Group": ["BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV"],
}

# Business keywords that anchor the semantic check for names that are also common words.
PROFILE_KEYWORDS: dict[str, str] = {
    "TITAN": "Titan Company, Tanishq jewellery, watches, eyewear, retail stores, gold",
    "TRENT": "Trent Limited, Westside and Zudio fashion retail stores, apparel, Tata group retailer",
    "ETERNAL": "Eternal Limited, Zomato, Blinkit, food delivery, quick commerce, restaurants, app",
    "INDIGO": "IndiGo, InterGlobe Aviation, airline, flights, passengers, aircraft, fares",
    "RELIANCE": "Reliance Industries, Jio, Reliance Retail, oil refining, petrochemicals, Mukesh Ambani",
    "BEL": "Bharat Electronics, defence electronics, radars, military equipment, government orders",
    "BSE": "BSE Ltd, stock exchange operator, trading platform, brokers, listing, derivatives, transaction revenue",
    "ITC": "ITC Limited, cigarettes, FMCG, hotels, agri business, paperboards, Aashirvaad",
    "TMPV": "Tata Motors passenger vehicles, cars, electric vehicles, Jaguar Land Rover, Nexon, SUVs",
    "SBIN": "State Bank of India, public sector bank, loans, deposits, branches",
    "LT": "Larsen & Toubro, engineering and construction, infrastructure projects, order book, defence, IT services",
}

_SUFFIX = re.compile(r"\b(ltd|limited|corporation|corp|inc|co|company)\b\.?", re.IGNORECASE)
COMPANY_SUFFIXES = frozenset("ltd limited corporation corp inc co company".split())


@dataclass
class UniverseCompany:
    ticker: str
    name: str
    isin: str
    nse_industry: str
    bse_code: str | None
    indices: tuple[str, ...]
    sector: str
    provider_symbol: str
    aliases: list[tuple[str, AliasType, bool]] = field(default_factory=list)
    profile: str = ""

    @property
    def in_nifty50(self) -> bool:
        return "NIFTY50" in self.indices

    @property
    def in_niftybank(self) -> bool:
        return BANK_INDEX in self.indices

    @property
    def in_sensex(self) -> bool:
        return "SENSEX" in self.indices


def _clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", _SUFFIX.sub("", name).replace("  ", " ")).strip(" .,")


def sector_for(ticker: str, industry: str, indices: tuple[str, ...]) -> str:
    if ticker in TICKER_SECTOR_OVERRIDES:
        return TICKER_SECTOR_OVERRIDES[ticker]
    if BANK_INDEX in indices:
        return "Banking"
    return INDUSTRY_TO_SECTOR.get(industry, "Financial Services")


def build_universe() -> list[UniverseCompany]:
    companies: list[UniverseCompany] = []
    for ticker, name, isin, industry, bse_code, indices in UNIVERSE:
        sector = sector_for(ticker, industry, indices)
        aliases: dict[str, tuple[str, AliasType, bool]] = {}

        def add(alias: str, kind: AliasType, ambiguous: bool, _store=aliases) -> None:
            key = normalize_alias(alias)
            if key and key not in _store:
                _store[key] = (alias, kind, ambiguous)

        for alias, kind, ambiguous in CURATED_ALIASES.get(ticker, []):
            add(alias, kind, ambiguous)
        add(_clean_name(name), AliasType.NAME, False)  # e.g. "Adani Enterprises"
        add(name.rstrip("."), AliasType.NAME, False)  # e.g. "Adani Enterprises Ltd"
        # Tickers with 4+ plain letters are distinctive enough to match as uppercase tokens.
        if re.fullmatch(r"[A-Z]{4,}", ticker):
            add(ticker, AliasType.TICKER, False)
        for group, members in GROUP_ALIASES.items():
            if ticker in members:
                add(group, AliasType.GROUP, False)

        profile = PROFILE_KEYWORDS.get(ticker) or f"{_clean_name(name)}, {industry}, {sector}"
        companies.append(
            UniverseCompany(
                ticker=ticker, name=name, isin=isin, nse_industry=industry, bse_code=bse_code,
                indices=indices, sector=sector, provider_symbol=f"{ticker}.NS",
                aliases=list(aliases.values()), profile=profile,
            )
        )  # fmt: skip
    return companies


__all__ = ["EXTRA_SECTORS", "SECTOR_DESCRIPTIONS", "UNIVERSE_AS_OF", "UniverseCompany", "build_universe"]

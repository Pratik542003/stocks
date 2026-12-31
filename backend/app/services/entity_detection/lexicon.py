"""Context cues and sector keyword rules. Plain data: edit to tune precision and recall."""

import re

# Words that, near an ambiguous name, indicate a company/stock context rather than everyday use.
COMPANY_CUES = frozenset(
    """shares share stock stocks ltd limited results earnings profit profits revenue dividend
    dividends stake ipo target price mcap brokerage brokerages quarter sales volumes rally
    rallies surges jumps slumps nifty sensex listed bonus split ebitda margin margins""".split()
)
_FISCAL = re.compile(r"^(q[1-4]|fy\d{2,4})$")
EXCHANGE_PREFIXES = frozenset({"nse", "bse"})  # "NSE: ITC", "BSE: LT"
CUE_WINDOW = 5  # tokens either side

# Neighbours that make a name refer to something else. e.g. "BSE Sensex" is the index, not BSE Ltd.
BLOCKERS: dict[str, frozenset[str]] = {
    "bse": frozenset("sensex smallcap midcap largecap listed india 500 100 200 250 and or".split()),
    # Different group entities that share the prefix.
    "sbi": frozenset("cards mutual general funds capital securities payment payments".split()),
    "itc": frozenset({"hotels", "infotech"}),
}
# Words just before a name that make it a venue ("trades at BSE", "listed on BSE"), not a company.
PREFIX_BLOCKERS: dict[str, frozenset[str]] = {"bse": frozenset("at on via through".split())}

# Exchange names are in nearly every market story, so for them market-wide words ("nifty",
# "listed"), semantic similarity and exchange prefixes are NOT evidence. Only company-specific
# words directly beside the name count.
STRICT_ALIASES = frozenset({"bse"})
STRICT_CUES = frozenset("shares share stock stocks ltd limited earnings results price target mcap dividend".split())
STRICT_WINDOW = 3


def is_cue(token: str) -> bool:
    return token in COMPANY_CUES or bool(_FISCAL.match(token))


# sector -> phrases. Regexes are word-bounded, case-insensitive. Bare "bank"/"power" are left out
# on purpose ("Bank of England", "power struggle"); sector tagging prefers precision.
SECTOR_KEYWORDS: dict[str, list[str]] = {
    "Banking": [r"banks", r"banking", r"lenders?", r"npas?", r"net interest margins?", r"credit growth",
                r"bank nifty", r"psu banks?", r"casa", r"loan growth"],
    "IT": [r"it services", r"it stocks?", r"it sector", r"it majors?", r"software services", r"deal wins?",
           r"h-?1b", r"outsourcing", r"nifty it", r"tech spending"],
    "Pharma": [r"pharma\w*", r"drug ?makers?", r"usfda", r"us fda", r"generics?", r"hospitals?",
               r"healthcare", r"clinical trials?"],
    "Automobile": [r"automobiles?", r"auto sales", r"auto stocks?", r"two-?wheelers?", r"passenger vehicles?",
                   r"electric vehicles?", r"evs?", r"carmakers?", r"auto ?makers?", r"tractors?", r"nifty auto"],
    "FMCG": [r"fmcg", r"consumer goods", r"packaged foods?", r"rural demand"],
    "Energy": [r"power demand", r"power generation", r"power stocks?", r"thermal power", r"coal",
               r"electricity", r"power utilit\w+"],
    "Oil and Gas": [r"crude(?: oil)?", r"brent", r"opec\+?", r"oil prices?", r"oil marketing", r"omcs?",
                    r"refiners?", r"refining", r"natural gas", r"petrol", r"diesel", r"lng"],
    "Metals": [r"steel", r"alumin(?:i|)um", r"copper", r"iron ore", r"metals?", r"nifty metal", r"mining", r"zinc"],
    "Defence": [r"defen[cs]e", r"missiles?", r"military", r"fighter jets?", r"defence orders?"],
    "Infrastructure": [r"infrastructure", r"infra stocks?", r"roads?", r"highways?", r"railways?", r"capex",
                       r"construction", r"order book", r"ports?"],
    "Real Estate": [r"real estate", r"realty", r"housing", r"property prices?", r"home loans?", r"housing demand",
                    r"developers?"],
    "Telecom": [r"telecom\w*", r"mobile tariffs?", r"spectrum", r"5g", r"subscribers", r"arpu"],
    "Chemicals": [r"chemicals?", r"specialty chemicals?", r"agrochemicals?"],
    "Aviation": [r"airlines?", r"aviation", r"air traffic", r"air passengers?", r"jet fuel", r"aircraft", r"airports?"],
    "Renewable Energy": [r"solar", r"wind power", r"renewable energy", r"green hydrogen", r"clean energy"],
    "Financial Services": [r"nbfcs?", r"insurance", r"insurers?", r"asset management", r"mutual funds?",
                           r"brokerages?", r"stock exchanges?", r"capital markets?", r"financial services"],
    "Consumer Durables": [r"paints?", r"jewell?ery", r"home appliances?", r"consumer durables?", r"watches"],
    "Consumer Services & Retail": [r"quick commerce", r"food delivery", r"retailers?", r"retail stores?",
                                   r"e-?commerce", r"restaurants?"],
    "Cement & Construction Materials": [r"cement", r"building materials?", r"cement prices?"],
}

SECTOR_PATTERNS: dict[str, re.Pattern[str]] = {
    sector: re.compile(r"\b(?:" + "|".join(phrases) + r")\b", re.IGNORECASE)
    for sector, phrases in SECTOR_KEYWORDS.items()
}

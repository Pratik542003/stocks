"""Configurable knowledge: how each event variant usually affects sectors and companies.

These are textbook relationships encoded as editable rules, each with a plain-language
rationale. They are expectations, not measurements: Phase 7 backtests how often they held.
`strength` (0..1) is how strongly the sector typically responds, not a forecast size.
"""

from dataclasses import dataclass

from app.models.enums import Direction, EventType

B, R, M, N = Direction.BULLISH, Direction.BEARISH, Direction.MIXED, Direction.NEUTRAL


@dataclass(frozen=True)
class Effect:
    sector: str
    direction: Direction
    strength: float
    rationale: str
    # If set, the effect applies only to these tickers (e.g. exporters within Pharma) and no
    # sector-wide claim is made.
    only: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompanyEffect:
    direction: Direction
    strength: float
    rationale: str


def _e(sector: str, direction: Direction, strength: float, rationale: str, only: tuple[str, ...] = ()) -> Effect:
    return Effect(sector, direction, strength, rationale, only)


_NBFCS = ("BAJFINANCE", "BAJAJFINSV", "SHRIRAMFIN", "JIOFIN")  # lenders, as opposed to insurers or exchanges
_PHARMA_EXPORTERS = ("SUNPHARMA", "DRREDDY", "CIPLA")  # hospitals are not exporters


_RATE_EASING = (
    _e("Real Estate", B, 0.8, "Lower rates cut home-loan EMIs and developer financing costs, supporting demand."),
    _e("Banking", M, 0.6, "Cheaper funding and stronger loan demand help, but lending yields reprice faster than deposit costs, which can squeeze margins."),
    _e("Automobile", B, 0.6, "Cheaper vehicle loans support demand."),
    _e("Financial Services", B, 0.6, "Lower borrowing costs help NBFC margins and loan growth.", _NBFCS),
    _e("Infrastructure", B, 0.4, "Lower financing costs support capex-heavy projects."),
    _e("Consumer Durables", B, 0.4, "Cheaper consumer finance supports big-ticket purchases."),
)
_RATE_TIGHTENING = (
    _e("Real Estate", R, 0.8, "Higher rates raise EMIs and developer financing costs, dampening demand."),
    _e("Banking", M, 0.6, "Wider lending margins help, but costlier credit can slow loan growth and raise bad-loan risk."),
    _e("Automobile", R, 0.6, "Costlier vehicle loans weigh on demand."),
    _e("Financial Services", R, 0.6, "Higher borrowing costs squeeze NBFC margins and loan growth.", _NBFCS),
    _e("Infrastructure", R, 0.4, "Higher financing costs weigh on capex-heavy projects."),
    _e("Consumer Durables", R, 0.4, "Costlier consumer finance weighs on big-ticket purchases."),
)
_FED_EASING = (
    _e("IT", B, 0.5, "Lower US rates support US client spending and technology valuations."),
    _e("Financial Services", B, 0.4, "Easier global liquidity tends to lift foreign inflows into Indian equities."),
    _e("Banking", B, 0.3, "Foreign inflows into heavily foreign-owned banks tend to rise when global liquidity eases."),
    _e("Metals", B, 0.3, "A softer dollar tends to support commodity prices."),
)
_FED_TIGHTENING = (
    _e("IT", R, 0.4, "Higher US rates can weigh on US client spending and technology valuations."),
    _e("Financial Services", R, 0.4, "Tighter global liquidity tends to trigger foreign outflows from Indian equities."),
    _e("Banking", R, 0.3, "Foreign outflows hit heavily foreign-owned banks."),
    _e("Metals", R, 0.3, "A stronger dollar tends to weigh on commodity prices."),
)

SECTOR_EFFECTS: dict[tuple[EventType, str], tuple[Effect, ...]] = {
    (EventType.RBI_MONETARY_POLICY, "easing"): _RATE_EASING,
    (EventType.RBI_MONETARY_POLICY, "tightening"): _RATE_TIGHTENING,
    (EventType.INTEREST_RATES, "easing"): _RATE_EASING,
    (EventType.INTEREST_RATES, "tightening"): _RATE_TIGHTENING,
    (EventType.US_FED_POLICY, "easing"): _FED_EASING,
    (EventType.US_FED_POLICY, "tightening"): _FED_TIGHTENING,
    (EventType.INFLATION, "rising"): (
        _e("FMCG", R, 0.5, "Higher input and packaging costs squeeze margins and may slow volumes."),
        _e("Real Estate", R, 0.4, "Rising inflation raises expectations of tighter policy and costlier loans."),
        _e("Consumer Durables", R, 0.4, "Input-cost pressure and weaker discretionary demand."),
        _e("Automobile", R, 0.3, "Higher costs and tighter-policy expectations weigh on demand."),
        _e("Banking", M, 0.3, "Expected rate hikes widen margins but can slow credit growth."),
    ),
    (EventType.INFLATION, "easing"): (
        _e("FMCG", B, 0.5, "Lower input costs support margins and volumes."),
        _e("Real Estate", B, 0.4, "Cooling inflation raises hopes of lower rates."),
        _e("Consumer Durables", B, 0.4, "Easing costs and stronger discretionary demand."),
        _e("Automobile", B, 0.3, "Lower costs and easier-policy expectations support demand."),
        _e("Banking", M, 0.3, "Expected rate cuts help loan demand but can pressure margins."),
    ),
    (EventType.GDP, "strong"): (
        _e("Banking", B, 0.5, "Faster growth lifts credit demand and asset quality."),
        _e("Infrastructure", B, 0.5, "Stronger growth supports capex and order inflows."),
        _e("Automobile", B, 0.4, "Rising incomes support vehicle demand."),
        _e("Real Estate", B, 0.3, "Stronger growth supports housing demand."),
        _e("Consumer Durables", B, 0.3, "Rising incomes support discretionary purchases."),
    ),
    (EventType.GDP, "weak"): (
        _e("Banking", R, 0.5, "Slower growth weakens credit demand and asset quality."),
        _e("Infrastructure", R, 0.5, "Slower growth weighs on capex and order inflows."),
        _e("Automobile", R, 0.4, "Weaker incomes weigh on vehicle demand."),
        _e("Real Estate", R, 0.3, "Slower growth weighs on housing demand."),
        _e("Consumer Durables", R, 0.3, "Weaker incomes weigh on discretionary purchases."),
    ),
    (EventType.CRUDE_OIL, "rising"): (
        _e("Aviation", R, 0.8, "Jet fuel is a large share of airline costs."),
        _e("Consumer Durables", R, 0.5, "Paints and plastics use crude-derived inputs, so costs rise.", ("ASIANPAINT",)),
        _e("Chemicals", R, 0.4, "Crude-linked feedstock costs rise."),
        _e("Automobile", R, 0.4, "Higher input and fuel costs weigh on costs and demand."),
        _e("FMCG", R, 0.3, "Packaging and logistics costs rise."),
        _e("Cement & Construction Materials", R, 0.3, "Fuel and freight costs rise."),
        _e("Oil and Gas", M, 0.6, "Producers gain from higher prices; oil marketing companies can be squeezed if retail prices are held, so the net effect depends on the company."),
    ),
    (EventType.CRUDE_OIL, "falling"): (
        _e("Aviation", B, 0.8, "Lower jet fuel costs lift airline margins."),
        _e("Consumer Durables", B, 0.5, "Paints and plastics input costs ease.", ("ASIANPAINT",)),
        _e("Chemicals", B, 0.4, "Crude-linked feedstock costs ease."),
        _e("Automobile", B, 0.4, "Lower fuel and input costs help costs and demand."),
        _e("FMCG", B, 0.3, "Packaging and logistics costs ease."),
        _e("Cement & Construction Materials", B, 0.3, "Fuel and freight costs ease."),
        _e("Oil and Gas", M, 0.6, "Producers lose realisations; marketing companies may gain margins, so the net effect depends on the company."),
    ),
    (EventType.CURRENCY, "weakening"): (
        _e("IT", B, 0.6, "Most revenue is in US dollars while costs are in rupees."),
        _e("Pharma", B, 0.5, "Export-heavy earnings are in dollars.", _PHARMA_EXPORTERS),
        _e("Aviation", R, 0.6, "Fuel and aircraft leases are dollar-linked."),
        _e("Oil and Gas", M, 0.4, "Import bills rise for refiners while producers earn in dollars."),
    ),
    (EventType.CURRENCY, "strengthening"): (
        _e("IT", R, 0.6, "Dollar revenues convert into fewer rupees."),
        _e("Pharma", R, 0.5, "Export earnings convert into fewer rupees.", _PHARMA_EXPORTERS),
        _e("Aviation", B, 0.6, "Dollar-linked fuel and lease costs fall in rupee terms."),
        _e("Oil and Gas", M, 0.4, "Import bills fall for refiners while producers' rupee realisations dip."),
    ),
    (EventType.FII_DII_ACTIVITY, "outflow"): (
        _e("Banking", R, 0.6, "Banks carry high foreign ownership and are the largest index weights."),
        _e("Financial Services", R, 0.5, "Heavily foreign-owned and sensitive to flows."),
        _e("IT", R, 0.3, "Large-cap holdings see selling pressure."),
    ),
    (EventType.FII_DII_ACTIVITY, "inflow"): (
        _e("Banking", B, 0.6, "Banks carry high foreign ownership and are the largest index weights."),
        _e("Financial Services", B, 0.5, "Heavily foreign-owned and sensitive to flows."),
        _e("IT", B, 0.3, "Large-cap holdings see buying support."),
    ),
    (EventType.GEOPOLITICAL, "escalation"): (
        _e("Defence", B, 0.7, "Higher demand and order visibility for defence suppliers."),
        _e("Oil and Gas", M, 0.5, "Supply fears lift crude, helping producers and hurting marketing companies."),
        _e("Aviation", R, 0.5, "Higher fuel costs and airspace disruption."),
        _e("IT", R, 0.3, "Risk-off sentiment and client budget caution."),
    ),
    (EventType.GEOPOLITICAL, "de-escalation"): (
        _e("Defence", R, 0.4, "Easing tensions reduce urgency of defence spending."),
        _e("Aviation", B, 0.4, "Lower fuel costs and reopened airspace."),
        _e("Oil and Gas", M, 0.4, "Crude supply fears fade: producers lose, marketing companies gain."),
    ),
}

# Named-company overrides where one sector contains opposite cases.
COMPANY_EFFECTS: dict[tuple[EventType, str], dict[str, CompanyEffect]] = {
    (EventType.CRUDE_OIL, "rising"): {
        "ONGC": CompanyEffect(B, 0.7, "Higher crude lifts upstream realisations."),
        "RELIANCE": CompanyEffect(M, 0.4, "Integrated refiner and retailer: refining and upstream gains are offset by input costs."),
    },
    (EventType.CRUDE_OIL, "falling"): {
        "ONGC": CompanyEffect(R, 0.7, "Lower crude cuts upstream realisations."),
        "RELIANCE": CompanyEffect(M, 0.4, "Integrated refiner and retailer: cheaper inputs help, lower upstream realisations hurt."),
    },
    (EventType.CURRENCY, "weakening"): {
        "ONGC": CompanyEffect(B, 0.5, "Dollar-linked crude realisations rise in rupee terms."),
    },
    (EventType.CURRENCY, "strengthening"): {
        "ONGC": CompanyEffect(R, 0.5, "Dollar-linked crude realisations fall in rupee terms."),
    },
}

# Company-specific events: variant -> effect on the named company.
COMPANY_EVENT_EFFECTS: dict[tuple[EventType, str], CompanyEffect] = {
    (EventType.CORPORATE_EARNINGS, "beat"): CompanyEffect(B, 0.6, "Results beat expectations, which usually lifts the stock near term."),
    (EventType.CORPORATE_EARNINGS, "miss"): CompanyEffect(R, 0.6, "Results missed expectations, which usually weighs on the stock near term."),
    (EventType.QUARTERLY_RESULTS, "beat"): CompanyEffect(B, 0.6, "Results beat expectations, which usually lifts the stock near term."),
    (EventType.QUARTERLY_RESULTS, "miss"): CompanyEffect(R, 0.6, "Results missed expectations, which usually weighs on the stock near term."),
    (EventType.ORDER_WIN, "win"): CompanyEffect(B, 0.6, "A new order adds to the order book and revenue visibility."),
    (EventType.CREDIT_RATING, "upgrade"): CompanyEffect(B, 0.5, "A higher rating lowers borrowing costs and signals stronger credit quality."),
    (EventType.CREDIT_RATING, "downgrade"): CompanyEffect(R, 0.6, "A lower rating raises borrowing costs and signals weaker credit quality."),
    (EventType.DIVIDEND_SPLIT, "payout"): CompanyEffect(B, 0.3, "Cash returns and splits tend to be received well, though the effect is usually small."),
    (EventType.DIVIDEND_SPLIT, "reduced"): CompanyEffect(R, 0.5, "A reduced or skipped payout can signal cash pressure."),
    (EventType.MANAGEMENT_CHANGE, "departure"): CompanyEffect(R, 0.4, "Abrupt leadership exits raise uncertainty about strategy."),
    (EventType.MANAGEMENT_CHANGE, "appointment"): CompanyEffect(N, 0.2, "Leadership appointments are usually neutral unless the choice surprises the market."),
    (EventType.REGULATORY_ACTION, "adverse"): CompanyEffect(R, 0.7, "Penalties, bans or probes add compliance cost and reputational risk."),
    (EventType.REGULATORY_ACTION, "favourable"): CompanyEffect(B, 0.5, "A favourable regulatory outcome removes an overhang."),
}
MNA_TARGET = CompanyEffect(B, 0.7, "Takeover targets typically trade up toward the offer price.")
MNA_ACQUIRER = CompanyEffect(M, 0.5, "Acquirers often fall on deal cost and financing worries but can gain from synergies.")
MNA_UNKNOWN_ROLE = CompanyEffect(M, 0.5, "A deal affects both sides differently; this company's role is unclear from the text.")
MNA_CALLED_OFF_TARGET = CompanyEffect(R, 0.7, "A target usually falls when the offer is withdrawn.")

# Market-wide regulatory news with no company named: sector by source when no sector was tagged.
REGULATORY_SOURCE_SECTOR: dict[str, Effect] = {
    "sebi": _e("Financial Services", M, 0.4, "Changes to market rules can cut broker and exchange activity while improving safeguards."),
    "rbi": _e("Banking", M, 0.3, "Regulatory directions to banks change compliance costs and lending room."),
}

VARIANT_PHRASES = {
    "easing": "easing (rate cut / lower)", "tightening": "tightening (rate hike / higher)", "hold": "unchanged",
    "rising": "rising", "falling": "falling", "weakening": "weakening", "strengthening": "strengthening",
    "strong": "strong", "weak": "weak", "outflow": "outflows", "inflow": "inflows",
    "escalation": "escalating", "de-escalation": "de-escalating", "supportive": "supportive", "burdensome": "burdensome",
    "beat": "ahead of expectations", "miss": "below expectations", "upgrade": "an upgrade", "downgrade": "a downgrade",
    "reaffirmed": "reaffirmed", "adverse": "adverse", "favourable": "favourable", "payout": "a payout",
    "reduced": "a reduced payout", "departure": "a departure", "appointment": "an appointment",
    "announced": "announced", "called-off": "called off", "win": "a win",
}  # fmt: skip


def rules_fingerprint() -> str:
    """Short hash of every rule above, so editing a rule changes the impact engine's version."""
    import hashlib

    blob = repr((SECTOR_EFFECTS, COMPANY_EFFECTS, COMPANY_EVENT_EFFECTS, REGULATORY_SOURCE_SECTOR))
    return hashlib.sha256(blob.encode()).hexdigest()[:8]


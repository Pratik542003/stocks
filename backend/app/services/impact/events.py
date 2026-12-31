"""Event definitions: how each event type is recognised, what it did (its *variant*), how
important it is and how fast markets usually react.

Plain data you can edit. Weights are rough rule strengths in 0..1; several matches combine
as a noisy-OR. Importance and horizon are editorial priors, not learned from data.
"""

import re
from dataclasses import dataclass, field, replace
from typing import Literal

from app.models.enums import EventType, TimeHorizon

Scope = Literal["macro", "policy", "company"]
I = re.IGNORECASE  # noqa: E741


def rx(pattern: str, flags: int = I) -> re.Pattern[str]:
    return re.compile(pattern, flags | re.DOTALL)


@dataclass(frozen=True)
class VariantSpec:
    """A variant is recognised when `trigger` matches and, if given, `anchor` is within
    `window` characters of it (so "raises" counts for a rate only when near the word "rate").
    With `anchor_first` the anchor must come *before* the trigger ("crude surges", "rupee
    slips"), which stops "rupee slips ... as oil prices climb" being read as oil falling."""

    name: str
    trigger: re.Pattern[str]
    anchor: re.Pattern[str] | None = None
    window: int = 45
    anchor_first: bool = False


@dataclass(frozen=True)
class EventDefinition:
    event: EventType
    description: str  # embedded for the ML side
    examples: tuple[str, ...]  # short example headlines, also embedded
    patterns: tuple[tuple[re.Pattern[str], float], ...]
    importance: float  # 0..1 how market-moving this kind of news usually is
    horizon: TimeHorizon
    scope: Scope  # where the impact lands: whole economy / sectors via policy / named companies
    variants: tuple[VariantSpec, ...] = field(default_factory=tuple)
    label: str = ""  # human description of the variant set, for the rules endpoint
    # Wording that shows the headline is NOT this event (e.g. a routine liquidity auction is not a
    # policy decision). A match in the title scales the confidence by SUPPRESS_FACTOR.
    suppressors: tuple[re.Pattern[str], ...] = field(default_factory=tuple)


SUPPRESS_FACTOR = 0.35


RATE_ANCHOR = rx(r"\b(rates?|repo|CRR|SLR|MCLR|yields?|policy)\b")
RATE_VARIANTS = (
    VariantSpec("easing", rx(r"\b(cuts?|cutting|reduc\w+|lowers?|lowered|slash\w*|trims?|eases?|easing|dovish)\b"), RATE_ANCHOR),
    VariantSpec("tightening", rx(r"\b(hikes?|hiking|raises?|raised|increases?|lifts?|tighten\w*|hawkish)\b"), RATE_ANCHOR),
    VariantSpec("hold", rx(r"\b(unchanged|holds?|keeps?|maintains?|retains?|pauses?|paused|status quo|steady)\b"), RATE_ANCHOR),
)  # fmt: skip

EVENTS: dict[EventType, EventDefinition] = {}


def _add(d: EventDefinition) -> None:
    EVENTS[d.event] = d


_add(EventDefinition(
    EventType.RBI_MONETARY_POLICY,
    "Reserve Bank of India monetary policy decision on the repo rate, reserve ratios and liquidity stance",
    ("RBI cuts repo rate by 25 bps", "RBI keeps repo rate unchanged, retains neutral stance",
     "RBI Monetary Policy Committee announces policy decision", "RBI governor signals liquidity measures"),
    ((rx(r"\brepo rate\b"), 0.6), (rx(r"\b(monetary policy( committee| statement| review)?|MPC)\b"), 0.5),
     (rx(r"\b(reverse repo|cash reserve ratio|CRR|SLR|standing deposit facility|policy rate)\b"), 0.4),
     (rx(r"\b(RBI|Reserve Bank)( governor)?\b.{0,60}\b(rate|policy|liquidity|stance)\b"), 0.4)),
    0.90, TimeHorizon.DAYS_1_3, "macro", RATE_VARIANTS, "rate decision: easing / tightening / hold",
    suppressors=(rx(r"\b(auctions?|VRR|VRRR|variable rate|LAF|liquidity adjustment|treasury bills?|T-bills?|g-?sec|money market operations|OMO)\b"),),
))  # fmt: skip
_add(EventDefinition(
    EventType.US_FED_POLICY,
    "US Federal Reserve FOMC interest rate decision, minutes and policy outlook",
    ("Fed holds rates steady, signals cautious outlook", "Federal Reserve cuts interest rates by 25 basis points",
     "FOMC minutes show officials divided on rate path", "Powell says inflation still too high"),
    ((rx(r"\bFOMC\b"), 0.6), (rx(r"\b(Federal Reserve|(?-i:Fed))\b.{0,60}\b(rates?|policy|minutes|meeting|stance|cuts?|hikes?|holds?|decision)\b"), 0.6),
     (rx(r"\b(Jerome )?Powell\b"), 0.4), (rx(r"\bFed (funds|chair)\b"), 0.5)),
    0.80, TimeHorizon.DAYS_1_3, "macro", RATE_VARIANTS, "rate decision: easing / tightening / hold",
))  # fmt: skip
_add(EventDefinition(
    EventType.INFLATION,
    "Inflation data such as consumer price index and wholesale price index readings",
    ("India's retail inflation eases to 4.2% in November", "CPI inflation surges on food prices",
     "Wholesale inflation rises for third month"),
    ((rx(r"\binflation\b"), 0.6), (rx(r"\b(CPI|WPI|consumer price index|wholesale price index)\b"), 0.6)),
    0.70, TimeHorizon.DAYS_1_3, "macro",
    (VariantSpec("rising", rx(r"\b(rises?|surges?|accelerates?|climbs?|jumps?|spikes?|higher|hits|heats up|quickens)\b"), rx(r"\b(inflation|CPI|WPI|prices?)\b")),
     VariantSpec("easing", rx(r"\b(eases?|cools?|falls?|softens?|declines?|drops?|lower|slows?|moderates?|dips?)\b"), rx(r"\b(inflation|CPI|WPI|prices?)\b"))),
    "inflation: rising / easing",
))  # fmt: skip
_add(EventDefinition(
    EventType.GDP,
    "Gross domestic product growth figures and economic growth forecasts",
    ("India's GDP grows 7.4% in the second quarter", "Economy slows as GDP growth misses estimates",
     "World Bank raises India growth forecast"),
    ((rx(r"\bGDP\b"), 0.6), (rx(r"\bgross domestic product\b"), 0.6), (rx(r"\beconomic growth\b"), 0.35),
     (rx(r"\beconomy (expanded|expands|grew|grows|contracted|contracts|shrank|slowed|slows)\b"), 0.5),
     (rx(r"\b(growth forecast|growth projection)\b"), 0.4)),
    0.65, TimeHorizon.DAYS_1_3, "macro",
    (VariantSpec("strong", rx(r"\b(grows?|expands?|expanded|accelerates?|beats?|upgrades?|faster|fastest|strongest|brisk|rises?|jumps?|robust|strong|raises?)\b"), rx(r"\b(GDP|growth|economy|output)\b")),
     VariantSpec("weak", rx(r"\b(slows?|slowed|slowdown|contracts?|contracted|shrinks?|shrank|falls?|misses?|cuts?|downgrades?|lower|weak|weakest|slowest|lowest|sluggish|dips?)\b"), rx(r"\b(GDP|growth|economy|output)\b"))),
    "growth: strong / weak",
))  # fmt: skip
_add(EventDefinition(
    EventType.INTEREST_RATES,
    "Interest rates, bond yields and lending and deposit rates moving",
    ("Banks cut lending rates after policy move", "India 10-year bond yield climbs", "Home loan rates rise"),
    ((rx(r"\b(interest rates?|lending rates?|deposit rates?|MCLR|bond yields?|(10|ten)-year (yield|bond)|G-?sec yields?|borrowing costs?)\b"), 0.5),
     (rx(r"\brate (cut|hike)s?\b"), 0.5)),
    0.55, TimeHorizon.DAYS_1_3, "macro", RATE_VARIANTS, "rate move: easing / tightening / hold",
))  # fmt: skip
_add(EventDefinition(
    EventType.CRUDE_OIL,
    "Crude oil and Brent price moves, OPEC decisions and oil supply disruptions",
    ("Brent crude surges on supply disruption fears", "Oil prices fall as OPEC raises output", "Crude slumps to three-month low"),
    ((rx(r"\b(crude( oil)?|Brent|WTI|OPEC\+?)\b"), 0.6), (rx(r"\boil prices?\b"), 0.6),
     (rx(r"\boil (jumps?|surges?|climbs?|rises?|falls?|drops?|slumps?|slides?|rall(y|ies)|tumbles?|gains?|dips?)\b"), 0.6)),
    0.70, TimeHorizon.DAYS_1_3, "macro",
    (VariantSpec("rising", rx(r"\b(surges?|jumps?|climbs?|rises?|spikes?|rall(y|ies)|soars?|higher|gains?|hits? high|up)\b"), rx(r"\b(crude|oil|Brent|WTI)\b")),
     VariantSpec("falling", rx(r"\b(falls?|drops?|slumps?|tumbles?|slides?|plunges?|lower|declines?|dips?|slips?|sags?|retreats?|softens?|eases?|down)\b"), rx(r"\b(crude|oil|Brent|WTI)\b"))),
    "crude price: rising / falling",
))  # fmt: skip
_add(EventDefinition(
    EventType.CURRENCY,
    "Rupee and dollar currency movements and foreign exchange market developments",
    ("Rupee slips against dollar as oil prices climb", "Rupee hits record low", "Rupee gains on foreign inflows"),
    ((rx(r"\b(rupee|USD/INR|dollar index|forex|foreign exchange)\b"), 0.55), (rx(r"\bcurrency\b"), 0.35)),
    0.60, TimeHorizon.DAYS_1_3, "macro",
    (VariantSpec("weakening", rx(r"\b(falls?|slips?|weakens?|depreciates?|slumps?|slides?|dips?|declines?|loses|softens?|record low|hits? (a )?low|tumbles?|sinks?|drops?|losses|lower)\b"), rx(r"\brupee\b")),
     VariantSpec("strengthening", rx(r"\b(gains?|rises?|strengthens?|appreciates?|recovers?|rebounds?|firms?|rall(y|ies)|climbs?|jumps?|higher)\b"), rx(r"\brupee\b"))),
    "rupee: weakening / strengthening",
))  # fmt: skip
_add(EventDefinition(
    EventType.GEOPOLITICAL,
    "War, military conflict, sanctions, ceasefires and geopolitical tensions",
    ("Tensions escalate in the Middle East", "Ceasefire agreed after weeks of conflict", "New sanctions announced on Russia"),
    ((rx(r"\b(war|conflict|ceasefire|sanctions?|geopolitic\w*|military|missiles?|airstrikes?|invasion|tensions?|clashes|fighting|troops)\b"), 0.4),
     (rx(r"\b(Israel|Gaza|Ukraine|Russia|Iran|Taiwan|Red Sea|Middle East)\b"), 0.35)),
    0.65, TimeHorizon.WEEK_1, "macro",
    (VariantSpec("escalation", rx(r"\b(war|attacks?|strikes?|escalat\w*|tensions?|conflict|sanctions?|invasion|missiles?|clashes)\b")),
     VariantSpec("de-escalation", rx(r"\b(ceasefire|truce|peace|de-escalat\w*|talks|agreement|calm)\b"))),
    "geopolitics: escalation / de-escalation",
))  # fmt: skip
_add(EventDefinition(
    EventType.GOVERNMENT_POLICY,
    "Government of India policy decisions, cabinet approvals, schemes, subsidies, taxes and duties",
    ("Cabinet approves PLI scheme for electronics", "Government cuts customs duty on gold", "GST Council changes tax rates"),
    ((rx(r"\b(cabinet (approves|clears|okays)|(union )?cabinet|government (approves|announces|notifies|launches)|PLI scheme|GST council|policy (framework|reform))\b"), 0.5),
     (rx(r"\b(GST|disinvestment|customs duty|subsid(y|ies)|Ministry of)\b"), 0.4)),
    0.60, TimeHorizon.MONTH_1, "policy",
    (VariantSpec("supportive", rx(r"\b(allocations?|outlay|boost\w*|incentives?|subsid\w+|relief|push|support\w*|tax cuts?|(cuts?|reduces?|lowers?|scraps?) (the )?(customs |import )?(duty|duties|tax(es)?)|(higher|increased?|more) (allocations?|outlay|spending|capex))\b")),
     VariantSpec("burdensome", rx(r"\b((hikes?|raises?|imposes?|higher|increases?) (the )?(import |customs |export )?(duty|duties|tax(es)?|levy|cess|surcharge)|levy|levies|cess|surcharge|bans?|curbs?|restricts?|restrictions?)\b"))),
    "policy stance: supportive / burdensome",
))  # fmt: skip
_add(EventDefinition(
    EventType.UNION_BUDGET,
    "Union Budget announcements on spending allocations, taxes, fiscal deficit and sector measures",
    ("Union Budget proposes higher allocation for infrastructure and defence", "Budget raises capital expenditure target",
     "Finance Minister announces tax relief in Budget"),
    ((rx(r"\bUnion Budget\b"), 0.85), (rx(r"\b(?-i:Budget)\b"), 0.4), (rx(r"\bFinance Minister\b"), 0.3),
     (rx(r"\b(fiscal deficit|capital expenditure|capex target)\b"), 0.4)),
    0.95, TimeHorizon.WEEK_1, "policy",
    (VariantSpec("supportive", rx(r"\b(allocations?|outlay|boost\w*|incentives?|subsid\w+|relief|push|support\w*|tax cuts?|(cuts?|reduces?|lowers?) (the )?(customs |import )?(duty|duties|tax(es)?)|(higher|increased?|more) (allocations?|outlay|spending|capex))\b")),
     VariantSpec("burdensome", rx(r"\b((hikes?|raises?|imposes?|higher|increases?) (the )?(import |customs |export )?(duty|duties|tax(es)?|levy|cess|surcharge)|levy|levies|cess|surcharge|cuts? (allocation|spending|outlay)|curbs?)\b"))),
    "budget stance: supportive / burdensome",
))  # fmt: skip
_add(EventDefinition(
    EventType.CORPORATE_EARNINGS,
    "Company earnings: profit, revenue, margins and management guidance",
    ("Company reports record profit and raises guidance", "Net profit falls as margins shrink", "Earnings beat Street estimates"),
    ((rx(r"\b(earnings|net profit|profit after tax|PAT|EBITDA|operating profit|guidance|margins?)\b"), 0.35),
     (rx(r"\b(bottom line|top line|net income)\b|\btops? (forecasts?|estimates)\b"), 0.5),
     (rx(r"\b(profit|loss)(es)? (rises?|falls?|jumps?|surges?|declines?|climbs?|slumps?|dips?|grows?)\b"), 0.5),
     (rx(r"\b(monthly|quarterly|annual)( \w+){0,3} (sales|volumes|despatches|dispatches)\b|\b(sales|volumes) (rise|rose|jump|surge|fall|fell|decline)\w*"), 0.5),
     (rx(r"\b(beats?|misses|above|below|ahead of|lags?) (street |analyst |market )?(estimates|expectations)\b"), 0.6)),
    0.60, TimeHorizon.DAYS_1_3, "company",
    (VariantSpec("beat", rx(r"\b(above|beats?|ahead of|surpass\w*|exceeds?) (street |analyst |market )?(estimates|expectations)\b|\b(profit|PAT|revenue|earnings)\b.{0,25}\b(rises?|jumps?|surges?|climbs?|grows?|soars?|record)\b|\brecord (profit|revenue|sales)\b|\b(strong|robust|healthy|record)( \w+){0,3} (sales|volumes|demand)\b|\b(sales|volumes|demand) (is |are |remain |remained )?(strong|robust|healthy|record)\b")),
     VariantSpec("miss", rx(r"\b(below|misses|lags?|falls? short of|disappoints?) (street |analyst |market )?(estimates|expectations)\b|\b(profit|PAT|revenue|earnings)\b.{0,25}\b(falls?|slumps?|declines?|drops?|dips?|plunges?)\b|\bnet loss\b|\bloss widens\b|\b(weak|muted|poor|dismal)( \w+){0,3} (sales|volumes|demand)\b|\b(sales|volumes|demand) (is |are |remain |remained )?(weak|muted|poor|dismal|subdued)\b"))),
    "results: beat / miss",
))  # fmt: skip
_add(EventDefinition(
    EventType.QUARTERLY_RESULTS,
    "Quarterly financial results announcement for a company",
    ("TCS Q2 results: profit rises", "Q3 FY26 results: net profit beats estimates", "Company announces quarterly results"),
    ((rx(r"\b(Q[1-4]( ?FY ?\d{2,4})?|(first|second|third|fourth)[- ]quarter|quarterly)\b.{0,40}\b(results?|earnings|profit|numbers|net)\b"), 0.7),
     (rx(r"\b(quarterly|Q[1-4]) results?\b"), 0.7), (rx(r"\bQ[1-4]\b"), 0.4)),
    0.65, TimeHorizon.DAYS_1_3, "company", EVENTS[EventType.CORPORATE_EARNINGS].variants, "results: beat / miss",
))  # fmt: skip
_add(EventDefinition(
    EventType.MERGERS_ACQUISITIONS,
    "Mergers, acquisitions, takeovers, stake sales, demergers and open offers",
    ("Company to acquire rival in all-cash deal", "Japanese lender to acquire majority stake", "Board approves demerger"),
    ((rx(r"\b(acquires?|acquired|acquisition|merger|merges?|takeover|buyout|demerger|amalgamation|open offer|stake sale|slump sale)\b"), 0.7),
     (rx(r"\btakes? over\b|\bto take over\b"), 0.6),
     (rx(r"\b(to buy|buys?) .{0,30}stake\b"), 0.6)),
    0.70, TimeHorizon.MONTH_1, "company",
    (VariantSpec("called-off", rx(r"\b(calls? off|scraps?|terminates?|abandons?|withdraws?)\b")),
     VariantSpec("announced", rx(r"\b(to acquire|acquires?|to buy|buys?|merger|takeover|open offer|to merge)\b"))),
    "deal: announced / called-off",
))  # fmt: skip
_add(EventDefinition(
    EventType.REGULATORY_ACTION,
    "Regulatory actions: penalties, bans, probes, investigations and new rules from SEBI, RBI and other regulators",
    ("SEBI imposes penalty on company", "SEBI tightens margin norms for derivatives trading", "RBI imposes restrictions on bank"),
    ((rx(r"\b(SEBI|CCI|Competition Commission|SFIO|(?-i:ED|CBI))\b.{0,60}\b(orders?|penalty|fine|ban|probe|notice|action|norms|rules|investigation|bars|debars|directs)\b"), 0.7),
     (rx(r"\b(penalty|penalised|fined|show[- ]cause|debarred|barred|enforcement action|regulatory action|probe|investigation|recovery certificate)\b"), 0.5),
     (rx(r"\b(RBI|Reserve Bank)\b.{0,60}\b(penalty|imposes|restrictions?|cancels licen[cs]e)\b"), 0.6),
     (rx(r"\b(market )?(watchdog|regulator)\b.{0,60}\b(bars?|fines?|penali[sz]es?|orders?|probe|action)\b"), 0.7),
     (rx(r"\btightens? (the )?norms?\b"), 0.5), (rx(r"\bSecurities and Exchange Board of India\b"), 0.45)),
    0.55, TimeHorizon.WEEK_1, "company",
    (VariantSpec("adverse", rx(r"\b(penalty|penalis\w+|fines?|fined|bans?|barred|debar\w+|probe|show[- ]cause|restrictions?|investigation|tightens?|cancels?)\b")),
     VariantSpec("favourable", rx(r"\b(relief|clears?|exonerat\w+|lifts? (the )?ban|allows?|approves?|eases?)\b"))),
    "action: adverse / favourable",
))  # fmt: skip
_add(EventDefinition(
    EventType.IPO,
    "Initial public offerings: price band, subscription, anchor investors and listing",
    ("Mainboard IPO opens for subscription; price band announced", "IPO subscribed 20 times on final day", "Shares list at premium"),
    ((rx(r"\bIPOs?\b"), 0.7), (rx(r"\b(share sale opens|public issue|issue (opens|priced))\b"), 0.5),
     (rx(r"\b(initial public offering|price band|anchor investors?|GMP|grey market premium|listing gains?|mainboard|subscription status)\b"), 0.5)),
    0.30, TimeHorizon.INTRADAY, "company", (), "",
))  # fmt: skip
_add(EventDefinition(
    EventType.FII_DII_ACTIVITY,
    "Foreign and domestic institutional investor buying and selling in Indian equities",
    ("FIIs net sellers for third straight session", "FPIs pour money into Indian equities", "DIIs buy equities as foreign investors exit"),
    ((rx(r"\b(FIIs?|FPIs?|DIIs?|foreign (institutional|portfolio) investors?|foreign investors?|institutional investors)\b"), 0.7),
     (rx(r"\bnet (sellers?|buyers?)\b"), 0.5), (rx(r"\bforeign fund (outflows?|inflows?)\b"), 0.6)),
    0.50, TimeHorizon.DAYS_1_3, "macro",
    (VariantSpec("outflow", rx(r"\b(net sellers?|sell\w*|dump\w*|pull\w* out|outflows?|withdr\w+|exit\w*|offload\w*)\b"), rx(r"\b(FIIs?|FPIs?|foreign)\b"), 50),
     VariantSpec("inflow", rx(r"\b(net buyers?|buy\w*|pour\w*|inflows?|invest(s|ed|ing|ments?)?|infus\w+)\b"), rx(r"\b(FIIs?|FPIs?|foreign)\b"), 30)),
    "foreign flows: outflow / inflow",
))  # fmt: skip
_add(EventDefinition(
    EventType.GLOBAL_ECONOMIC,
    "Global economic developments: world growth, recession fears, major central banks, trade disputes and tariffs",
    ("IMF cuts global growth forecast", "Wall Street falls on recession fears", "US imposes new tariffs on imports"),
    ((rx(r"\b(global (economy|growth|markets?|recession|slowdown|output|demand|trade|outlook)|IMF|World Bank|recession|Wall Street|US economy|euro ?zone|ECB|Bank of Japan|Bank of England|trade war|tariffs?|nonfarm payrolls|US jobs)\b"), 0.5),
     (rx(r"\bchina'?s? (economy|growth|data)\b"), 0.5)),
    0.50, TimeHorizon.WEEK_1, "macro", (), "",
))  # fmt: skip
_add(EventDefinition(
    EventType.MANAGEMENT_CHANGE,
    "Changes in company leadership: new CEO, resignations, appointments and succession",
    ("Company appoints new CEO", "Chairman steps down", "CFO resigns with immediate effect"),
    ((rx(r"\b(appoints?|appointed|resigns?|resigned|steps? down|quits?|succession|successor)\b"), 0.5),
     (rx(r"\b(CEO|CFO|MD|chairman|managing director|chief executive|COO)\b"), 0.3)),
    0.40, TimeHorizon.WEEK_1, "company",
    (VariantSpec("departure", rx(r"\b(resigns?|resigned|steps? down|quits?|exits?|ousted)\b")),
     VariantSpec("appointment", rx(r"\b(appoints?|appointed|names?|elevates?|successor)\b"))),
    "leadership: departure / appointment",
))  # fmt: skip
_add(EventDefinition(
    EventType.ORDER_WIN,
    "A company wins a large order, contract or deal from a customer",
    ("Larsen & Toubro secures new orders in infrastructure segment", "Infosys bags multi-year deal from European client",
     "Company wins large contract from state utility"),
    ((rx(r"\b(bags?|wins?|secures?|bagged|won|receives?|lands?|gets?)\b.{0,40}\b(orders?|contracts?|deals?|projects?|mandate)\b"), 0.7),
     (rx(r"\border (book|inflow|worth)\b"), 0.5), (rx(r"\b(letter of award|LoA|work order)\b"), 0.7)),
    0.55, TimeHorizon.DAYS_1_3, "company", (), "",
))  # fmt: skip
_add(EventDefinition(
    EventType.CREDIT_RATING,
    "Credit rating actions: upgrades, downgrades, outlook changes by rating agencies",
    ("CRISIL upgrades company's rating to AAA", "Moody's downgrades outlook to negative", "ICRA reaffirms rating"),
    ((rx(r"\b(CRISIL|ICRA|CARE Ratings|India Ratings|Moody'?s|S&P Global Ratings|Fitch|Brickwork)\b"), 0.7),
     (rx(r"\b(credit rating|rating (upgrade|downgrade|outlook)|(upgrades?|downgrades?|reaffirms?|assigns?) .{0,30}rating|sovereign rating)\b"), 0.7)),
    0.50, TimeHorizon.WEEK_1, "company",
    (VariantSpec("upgrade", rx(r"\b(upgrades?|upgraded|raises? (the )?rating|positive outlook|outlook (to )?positive)\b")),
     VariantSpec("downgrade", rx(r"\b(downgrades?|downgraded|cuts? (the )?rating|negative outlook|outlook (to )?negative|rating watch negative)\b")),
     VariantSpec("reaffirmed", rx(r"\b(reaffirms?|reaffirmed|retains?|maintains?)\b"))),
    "rating: upgrade / downgrade / reaffirmed",
))  # fmt: skip
_add(EventDefinition(
    EventType.DIVIDEND_SPLIT,
    "Dividends, bonus issues, stock splits, buybacks and record dates",
    ("Board declares interim dividend", "Company announces 1:2 bonus issue and stock split", "Buyback announced at premium"),
    ((rx(r"\b(dividend|stock split|bonus (issue|shares)|record date|buyback|buy-back|share split|rights issue)\b"), 0.7),
     (rx(r"\b(per share payout|payout to shareholders|interim payout)\b"), 0.6)),
    0.40, TimeHorizon.DAYS_1_3, "company",
    (VariantSpec("reduced", rx(r"\b(cuts?|skips?|omits?|suspends?|defers?|passes on) (the |its )?dividend\b")),
     VariantSpec("payout", rx(r"\b(declares?|announces?|recommends?|approves?|dividend|bonus|buy-?back|split)\b"))),
    "payout: payout / reduced",
))  # fmt: skip

# Event types in a stable order, for catalogues and tie-breaking.
EVENT_ORDER = [e for e in EventType if e in EVENTS]

# Move-type events read "<subject> <verb>": the subject must come first and be close.
for _event in (EventType.INFLATION, EventType.GDP, EventType.CRUDE_OIL, EventType.CURRENCY, EventType.FII_DII_ACTIVITY):
    _d = EVENTS[_event]
    EVENTS[_event] = replace(_d, variants=tuple(replace(v, anchor_first=True, window=min(v.window, 35)) for v in _d.variants))
EVENTS[EventType.QUARTERLY_RESULTS] = replace(EVENTS[EventType.QUARTERLY_RESULTS], variants=EVENTS[EventType.CORPORATE_EARNINGS].variants)

# Words that turn a stated event into an expectation ("RBI may cut rates") and so lower confidence.
HEDGES = rx(r"\b(may|might|could|likely|expected to|expects?|seen|speculation|hopes?|bets?|anticipat\w+|ahead of|if|would|poised to|set to|likely to)\b")
NEGATIONS = rx(r"\b(no|not|without|rules? out|unlikely|won'?t|doesn'?t|isn'?t)\b\W+(\w+\W+){0,2}$")

# Source slugs that make an event type more likely (small priors; text evidence still decides).
SOURCE_PRIORS: dict[str, dict[EventType, float]] = {
    "sebi": {EventType.REGULATORY_ACTION: 0.6},
    "pib": {EventType.GOVERNMENT_POLICY: 0.35},
    "fed": {EventType.US_FED_POLICY: 0.3},
}


def events_fingerprint() -> str:
    """Short hash of every pattern, variant, importance and horizon."""
    import hashlib

    blob = repr([(d.event.value, [(p.pattern, w) for p, w in d.patterns], d.importance, d.horizon.value, [(v.name, v.trigger.pattern) for v in d.variants], [p.pattern for p in d.suppressors]) for d in EVENTS.values()])
    return hashlib.sha256(blob.encode()).hexdigest()[:8]


"""Reference data (sectors, indices, news sources, starter companies).

These are configuration defaults, not market data. Credibility scores are editorial priors
that you can tune; provider symbols follow Yahoo Finance conventions and are verified
against the live provider in Phase 6.
"""

from app.models.enums import AliasType, SourceType

SECTORS: list[tuple[str, str | None]] = [
    ("Banking", "^NSEBANK"),
    ("IT", "^CNXIT"),
    ("Pharma", "^CNXPHARMA"),
    ("Automobile", "^CNXAUTO"),
    ("FMCG", "^CNXFMCG"),
    ("Energy", "^CNXENERGY"),
    ("Oil and Gas", None),
    ("Metals", "^CNXMETAL"),
    ("Defence", None),
    ("Infrastructure", "^CNXINFRA"),
    ("Real Estate", "^CNXREALTY"),
    ("Telecom", None),
    ("Chemicals", None),
    ("Aviation", None),
    ("Renewable Energy", None),
    ("Financial Services", None),
]

# (symbol, name, provider_symbol, is_benchmark)
MARKET_INDICES: list[tuple[str, str, str, bool]] = [
    ("NIFTY50", "NIFTY 50", "^NSEI", True),
    ("SENSEX", "S&P BSE SENSEX", "^BSESN", True),
    ("BANKNIFTY", "NIFTY Bank", "^NSEBANK", False),
]

# (slug, name, type, base_url, credibility, requires_api_key, interval_minutes, license_notes)
NEWS_SOURCES: list[tuple[str, str, SourceType, str, float, bool, int, str]] = [
    ("gdelt", "GDELT Project", SourceType.GDELT, "https://api.gdeltproject.org", 0.55, False, 60,
     "Free, open data; attribute GDELT. Aggregator, so article quality varies."),
    ("newsapi", "NewsAPI", SourceType.API, "https://newsapi.org", 0.60, True, 60,
     "Free developer tier is limited and for development use; requires NEWSAPI_KEY."),
    ("rbi", "Reserve Bank of India", SourceType.REGULATOR, "https://www.rbi.org.in", 0.95, False, 30,
     "Official announcements; follow the RBI website terms of use."),
    ("sebi", "SEBI", SourceType.REGULATOR, "https://www.sebi.gov.in", 0.95, False, 30,
     "Official announcements; follow the SEBI website terms of use."),
    ("nse", "NSE India", SourceType.EXCHANGE, "https://www.nseindia.com", 0.90, False, 15,
     "Corporate announcements; automated access may be restricted, check NSE terms first."),
    ("bse", "BSE India", SourceType.EXCHANGE, "https://www.bseindia.com", 0.90, False, 15,
     "Corporate announcements; automated access may be restricted, check BSE terms first."),
    ("fed", "US Federal Reserve", SourceType.REGULATOR, "https://www.federalreserve.gov", 0.95, False, 60,
     "Public press releases via official RSS feeds."),
    ("pib", "Press Information Bureau", SourceType.GOVERNMENT, "https://pib.gov.in", 0.90, False, 60,
     "Government of India press releases; follow PIB terms of use."),
    ("rss-markets", "Public Financial RSS Feeds", SourceType.RSS, "", 0.70, False, 30,
     "Per-feed terms apply; only headlines and summaries are stored, always linked to the original."),
    ("sample", "Bundled Sample Data", SourceType.SAMPLE, "", 0.50, False, 0,
     "Synthetic fixtures for offline testing only. Always flagged is_sample=true."),
]

# (ticker, name, bse_code, sector, [(alias, type, ambiguous)])
COMPANIES: list[tuple[str, str, str, str, list[tuple[str, AliasType, bool]]]] = [
    ("RELIANCE", "Reliance Industries Limited", "500325", "Oil and Gas", [
        ("Reliance Industries", AliasType.NAME, False), ("Reliance", AliasType.NAME, True),
        ("RIL", AliasType.ABBREVIATION, True), ("Jio Platforms", AliasType.SUBSIDIARY, False)]),
    ("TCS", "Tata Consultancy Services Limited", "532540", "IT", [
        ("Tata Consultancy Services", AliasType.NAME, False), ("TCS", AliasType.TICKER, False)]),
    ("INFY", "Infosys Limited", "500209", "IT", [
        ("Infosys", AliasType.NAME, False), ("INFY", AliasType.TICKER, False)]),
    ("HDFCBANK", "HDFC Bank Limited", "500180", "Banking", [
        ("HDFC Bank", AliasType.NAME, False), ("HDFCBANK", AliasType.TICKER, False)]),
    ("ICICIBANK", "ICICI Bank Limited", "532174", "Banking", [
        ("ICICI Bank", AliasType.NAME, False), ("ICICIBANK", AliasType.TICKER, False)]),
    ("TATAMOTORS", "Tata Motors Limited", "500570", "Automobile", [
        ("Tata Motors", AliasType.NAME, False), ("TATAMOTORS", AliasType.TICKER, False),
        ("Jaguar Land Rover", AliasType.SUBSIDIARY, False)]),
    ("SBIN", "State Bank of India", "500112", "Banking", [
        ("State Bank of India", AliasType.NAME, False), ("SBI", AliasType.ABBREVIATION, True),
        ("SBIN", AliasType.TICKER, False)]),
    ("ADANIENT", "Adani Enterprises Limited", "512599", "Infrastructure", [
        ("Adani Enterprises", AliasType.NAME, False), ("ADANIENT", AliasType.TICKER, False)]),
    ("ITC", "ITC Limited", "500875", "FMCG", [
        ("ITC Limited", AliasType.NAME, False), ("ITC", AliasType.TICKER, True)]),
    ("LT", "Larsen & Toubro Limited", "500510", "Infrastructure", [
        ("Larsen & Toubro", AliasType.NAME, False), ("Larsen and Toubro", AliasType.NAME, False),
        ("L&T", AliasType.ABBREVIATION, True), ("LT", AliasType.TICKER, True)]),
]

# No automated fetcher: exchange sites restrict scraping, and the sample source is loaded on demand.
INACTIVE_BY_DEFAULT = {"nse", "bse", "sample"}

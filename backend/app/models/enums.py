import enum


class SourceType(enum.StrEnum):
    RSS = "rss"
    API = "api"
    GDELT = "gdelt"
    REGULATOR = "regulator"
    EXCHANGE = "exchange"
    GOVERNMENT = "government"
    SAMPLE = "sample"


class SentimentLabel(enum.StrEnum):
    POSITIVE = "Positive"
    NEGATIVE = "Negative"
    NEUTRAL = "Neutral"


class ImpactLevel(enum.StrEnum):
    VERY_HIGH = "Very High"
    HIGH = "High"
    MODERATE = "Moderate"
    LOW = "Low"
    NEGLIGIBLE = "Negligible"


class Direction(enum.StrEnum):
    BULLISH = "Bullish"
    BEARISH = "Bearish"
    NEUTRAL = "Neutral"
    MIXED = "Mixed"


class TimeHorizon(enum.StrEnum):
    INTRADAY = "Intraday"
    DAYS_1_3 = "1-3 days"
    WEEK_1 = "1 week"
    MONTH_1 = "1 month"
    LONG_TERM = "Long term"


class EventType(enum.StrEnum):
    RBI_MONETARY_POLICY = "RBI Monetary Policy"
    US_FED_POLICY = "US Federal Reserve Policy"
    INFLATION = "Inflation"
    GDP = "GDP"
    INTEREST_RATES = "Interest Rates"
    CRUDE_OIL = "Crude Oil Prices"
    CURRENCY = "Currency Movements"
    GEOPOLITICAL = "Geopolitical Events"
    GOVERNMENT_POLICY = "Government Policies"
    UNION_BUDGET = "Union Budget"
    CORPORATE_EARNINGS = "Corporate Earnings"
    QUARTERLY_RESULTS = "Quarterly Results"
    MERGERS_ACQUISITIONS = "Mergers and Acquisitions"
    REGULATORY_ACTION = "Regulatory Actions"
    IPO = "IPOs"
    FII_DII_ACTIVITY = "FII and DII Activity"
    GLOBAL_ECONOMIC = "Global Economic Events"
    MANAGEMENT_CHANGE = "Management Changes"
    ORDER_WIN = "Order Wins"
    CREDIT_RATING = "Credit Ratings"
    DIVIDEND_SPLIT = "Dividends and Stock Splits"
    OTHER = "Other"


class ClassificationMethod(enum.StrEnum):
    RULE = "rule"
    ML = "ml"
    HYBRID = "hybrid"


class AliasType(enum.StrEnum):
    TICKER = "ticker"
    NAME = "name"
    ABBREVIATION = "abbreviation"
    BRAND = "brand"
    SUBSIDIARY = "subsidiary"
    FORMER_NAME = "former_name"
    GROUP = "group"  # a business group (e.g. "Tata Group") that spans several companies


class MentionType(enum.StrEnum):
    NAME = "name"
    TICKER = "ticker"
    BRAND = "brand"
    FORMER_NAME = "former_name"
    SUBSIDIARY = "subsidiary"  # the text names a subsidiary or product of the company
    GROUP = "group"  # the text names a group the company belongs to
    FUZZY_NAME = "fuzzy_name"  # a named organisation resolved to the company by near-match


class PriceInterval(enum.StrEnum):
    MIN_15 = "15m"
    HOUR_1 = "1h"
    DAY_1 = "1d"


class AlertChannel(enum.StrEnum):
    TELEGRAM = "telegram"
    EMAIL = "email"
    WEBSOCKET = "websocket"


class AlertTrigger(enum.StrEnum):
    HIGH_IMPACT_NEWS = "high_impact_news"
    SENTIMENT_CHANGE = "sentiment_change"
    REGULATORY_ANNOUNCEMENT = "regulatory_announcement"
    EARNINGS_ANNOUNCEMENT = "earnings_announcement"
    GLOBAL_EVENT = "global_event"
    WATCHLIST_NEWS = "watchlist_news"


class DeliveryStatus(enum.StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"  # not attempted: channel not configured, no recipient, nobody connected


class BacktestStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"

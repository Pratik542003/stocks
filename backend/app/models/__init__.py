"""Import every model so `Base.metadata` is complete for Alembic and `create_all`."""

from app.database.base import Base
from app.models.analysis import (
    EventClassification,
    ModelVersion,
    SentimentResult,
    StockImpactAssessment,
)
from app.models.backtest import BacktestResult, BacktestRun
from app.models.entities import ArticleCompanyMention, ArticleSectorTag
from app.models.market import (
    Company,
    CompanyAlias,
    IndexPrice,
    MarketIndex,
    Sector,
    StockPrice,
)
from app.models.news import NewsArticle, NewsSource
from app.models.user import Alert, AlertDelivery, AlertEvent, User, Watchlist, WatchlistItem

__all__ = [
    "Alert",
    "AlertDelivery",
    "AlertEvent",
    "ArticleCompanyMention",
    "ArticleSectorTag",
    "BacktestResult",
    "BacktestRun",
    "Base",
    "Company",
    "CompanyAlias",
    "EventClassification",
    "IndexPrice",
    "MarketIndex",
    "ModelVersion",
    "NewsArticle",
    "NewsSource",
    "Sector",
    "SentimentResult",
    "StockImpactAssessment",
    "StockPrice",
    "User",
    "Watchlist",
    "WatchlistItem",
]

from fastapi import APIRouter

from app.api.v1.endpoints import (
    alerts,
    auth,
    backtest,
    entities,
    events,
    health,
    impact,
    market,
    news,
    sectors,
    sentiment,
    stocks,
    watchlists,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(news.router)
api_router.include_router(sentiment.router)
api_router.include_router(entities.router)
api_router.include_router(events.router)
api_router.include_router(impact.router)
api_router.include_router(stocks.router)
api_router.include_router(sectors.router)
api_router.include_router(market.router)
api_router.include_router(backtest.router)
api_router.include_router(watchlists.router)
api_router.include_router(alerts.router)

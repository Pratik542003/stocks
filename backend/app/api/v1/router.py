from fastapi import APIRouter

from app.api.v1.endpoints import auth, health, news, sentiment

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(news.router)
api_router.include_router(sentiment.router)

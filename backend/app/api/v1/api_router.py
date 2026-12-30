from fastapi import APIRouter
from app.api.v1.endpoints import health, optimization, chat, ticker

api_router = APIRouter()

api_router.include_router(health.router)
api_router.include_router(optimization.router)
api_router.include_router(chat.router)
api_router.include_router(ticker.router)


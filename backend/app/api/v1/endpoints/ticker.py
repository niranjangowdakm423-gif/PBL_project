import asyncio
import logging
import time
from typing import Dict, Optional, Tuple

import yfinance as yf
from fastapi import APIRouter, Query

logger = logging.getLogger("alphawise.ticker")
router = APIRouter(tags=["Ticker"])

# Simple in-memory cache: symbol -> (company_name, expiry_timestamp)
_NAME_CACHE: Dict[str, Tuple[Optional[str], float]] = {}
_CACHE_TTL_SECONDS = 86400  # 24 hours


def _lookup_ticker_name_sync(symbol: str) -> Optional[str]:
    """Fetch company short/long name from Yahoo Finance with caching."""
    sym = symbol.strip().upper()
    now = time.time()

    cached = _NAME_CACHE.get(sym)
    if cached and cached[1] > now:
        return cached[0]

    name: Optional[str] = None
    try:
        info = yf.Ticker(sym).info or {}
        raw_name = info.get("shortName") or info.get("longName") or info.get("displayName")
        if isinstance(raw_name, str) and raw_name.strip():
            name = raw_name.strip()
    except Exception as exc:
        logger.debug("Ticker name lookup failed for %s: %s", sym, exc)

    _NAME_CACHE[sym] = (name, now + _CACHE_TTL_SECONDS)
    return name


@router.get("/ticker-info", summary="Resolve company name for a ticker symbol")
async def get_ticker_info(symbol: str = Query(..., min_length=1, max_length=20)):
    sym = symbol.strip().upper()
    name = await asyncio.to_thread(_lookup_ticker_name_sync, sym)
    return {"symbol": sym, "name": name}

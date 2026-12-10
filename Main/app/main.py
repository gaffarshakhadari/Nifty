from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from app.config import logger, settings
from app.kite_service import kite_manager
from app.market_service import (
    MarketDataUnavailableError,
    get_5min_candles,
    get_live_indices,
    guard_prediction_readiness,
)
from app.routers.kite import router as kite_router

app = FastAPI(title=settings.APP_NAME)

# Mount without prefix because routes in app/routers/kite.py already declare full paths
app.include_router(kite_router)

# Keep your existing static files, Jinja2/HTML dashboard route ("/"), options, paper trading, and alert routers below


@app.get("/api/dashboard")
async def dashboard_data(symbol: str = Query(default="NIFTY 50")):
    conn = kite_manager.get_connection_status()
    if settings.DEMO_MODE:
        return {
            "status": "CONNECTED",
            "mode": "SIMULATED_DEMO",
            "connection": conn,
            "indices": get_live_indices().get("indices"),
        }

    if not conn["authenticated"]:
        return JSONResponse(
            status_code=401,
            content={
                "status": "EXPIRED",
                "mode": "LIVE_ZERODHA",
                "authenticated": False,
                "predictions_enabled": False,
                "error": conn.get("error") or "Kite session expired. Please login.",
                "indices": None,
            },
        )

    try:
        market = get_live_indices()
        return {
            "status": "CONNECTED",
            "mode": "LIVE_ZERODHA",
            "authenticated": True,
            "predictions_enabled": conn["predictions_enabled"],
            "connection": conn,
            "indices": market["indices"],
        }
    except MarketDataUnavailableError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "DATA UNAVAILABLE",
                "mode": "LIVE_ZERODHA",
                "authenticated": True,
                "predictions_enabled": False,
                "connection": conn,
                "error": str(exc),
                "indices": None,
            },
        )


@app.get("/api/market/indices")
@app.get("/api/market/live")
async def market_indices():
    try:
        return get_live_indices()
    except MarketDataUnavailableError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "DATA UNAVAILABLE",
                "mode": "LIVE_ZERODHA",
                "error": str(exc),
                "indices": None,
            },
        )


@app.get("/api/market/candles")
async def market_candles(
    symbol: str = Query(default="NIFTY 50"),
    days: int = Query(default=3, ge=1, le=15),
):
    try:
        return get_5min_candles(symbol_name=symbol, days=days)
    except MarketDataUnavailableError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "DATA UNAVAILABLE",
                "mode": "LIVE_ZERODHA",
                "symbol": symbol,
                "error": str(exc),
                "candles": [],
            },
        )

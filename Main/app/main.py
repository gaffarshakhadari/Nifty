from datetime import datetime
from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from app.config import settings
from app.kite_service import kite_manager
from app.market_clock import IST, get_nse_market_state
from app.market_service import (
    MarketDataUnavailableError,
    evaluate_signal_validity,
    get_5min_candles,
    get_live_indices,
    resolve_feed_status,
)
from app.routers.kite import router as kite_router

app = FastAPI(title=settings.APP_NAME)
app.include_router(kite_router)

# Store latest generated AI signal in memory (never shown as active when market is closed)
_LATEST_AI_SIGNAL: dict | None = None


@app.get("/api/health")
@app.get("/api/status")
@app.get("/api/kite/status")
async def system_status():
    feed = resolve_feed_status()
    conn = kite_manager.get_connection_status()
    return {
        **conn,
        **feed,
    }


@app.get("/api/dashboard")
async def dashboard_data(symbol: str = Query(default="NIFTY 50")):
    feed = resolve_feed_status()
    signal_state = evaluate_signal_validity(_LATEST_AI_SIGNAL)

    if not feed["authenticated"]:
        return JSONResponse(
            status_code=401,
            content={
                "status": "DISCONNECTED",
                "feed_status": "DISCONNECTED",
                "market_status": feed["market_status"],
                "market_reason": feed["market_reason"],
                "last_updated_ist": feed["last_updated_ist"],
                "authenticated": False,
                "predictions_enabled": False,
                "ai_signal": signal_state,
                "error": feed["error"],
                "indices": None,
            },
        )

    try:
        market = get_live_indices()
        return {
            "status": market["feed_status"],
            "feed_status": market["feed_status"],
            "market_status": market["market_status"],
            "market_reason": market["market_reason"],
            "last_updated_ist": market["last_updated_ist"],
            "authenticated": True,
            "predictions_enabled": market["predictions_enabled"],
            "ai_signal": signal_state,
            "indices": market["indices"],
            "error": market.get("error"),
        }
    except MarketDataUnavailableError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "STALE",
                "feed_status": "STALE",
                "market_status": feed["market_status"],
                "market_reason": feed["market_reason"],
                "last_updated_ist": feed["last_updated_ist"],
                "authenticated": True,
                "predictions_enabled": False,
                "ai_signal": signal_state,
                "indices": None,
                "error": str(exc),
            },
        )


@app.get("/api/market/indices")
@app.get("/api/market/live")
async def market_indices():
    try:
        return get_live_indices()
    except MarketDataUnavailableError as exc:
        feed = resolve_feed_status()
        return JSONResponse(
            status_code=503,
            content={
                "status": feed["feed_status"],
                "feed_status": feed["feed_status"],
                "market_status": feed["market_status"],
                "last_updated_ist": feed["last_updated_ist"],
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
        feed = resolve_feed_status()
        return JSONResponse(
            status_code=503,
            content={
                "status": feed["feed_status"],
                "market_status": feed["market_status"],
                "symbol": symbol,
                "vwap": None,
                "vwap_display": "N/A",
                "error": str(exc),
                "candles": [],
            },
        )


@app.post("/api/ai/predict")
@app.get("/api/ai/predict")
async def ai_predict(symbol: str = Query(default="NIFTY 50")):
    global _LATEST_AI_SIGNAL
    market_state = get_nse_market_state()

    if not market_state["is_open"]:
        return JSONResponse(
            status_code=409,
            content={
                "status": "MARKET CLOSED",
                "predictions_enabled": False,
                "ai_signal": evaluate_signal_validity(_LATEST_AI_SIGNAL),
                "error": f"Active predictions disabled: {market_state['reason']}.",
            },
        )

    try:
        indices = get_live_indices()
        candles = get_5min_candles(symbol_name=symbol, days=2)
    except MarketDataUnavailableError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "STALE",
                "predictions_enabled": False,
                "error": str(exc),
            },
        )

    # Note: candles["vwap"] is None when volume == 0 (spot index).
    # Pass candles["vwap"] into your Gemini prompt only if candles["vwap"] is not None.
    now_ist = datetime.now(IST)
    _LATEST_AI_SIGNAL = {
        "symbol": symbol,
        "session_date_ist": market_state["session_date_ist"],
        "generated_at_ist": now_ist.strftime("%d %b %Y, %I:%M:%S %p IST"),
        "ltp": indices["indices"].get(symbol, {}).get("ltp"),
        "vwap": candles["vwap"],
        "vwap_display": candles["vwap_display"],
        # Merge your existing Gemini AI analysis output fields here
    }
    return {
        "status": "LIVE",
        "predictions_enabled": True,
        "ai_signal": evaluate_signal_validity(_LATEST_AI_SIGNAL),
    }

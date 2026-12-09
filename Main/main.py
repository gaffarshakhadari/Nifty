import hmac
import logging
from contextlib import asynccontextmanager
from datetime import datetime
import pytz
from fastapi import FastAPI, Depends, Request, Response, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import get_settings
from app.database import init_db, SessionLocal, SignalRecord, NotificationPreference
from app.authentication import (
    create_session_token, require_auth, get_kite_login_url,
    exchange_request_token, get_kite_status,
    check_login_rate_limit, record_failed_login, clear_failed_logins
)
from app.market_data import (
    fetch_market_overview, fetch_historical_candles, fetch_raw_option_chain,
    INDEX_CONFIG, LiveMarketDataUnavailable
)
from app.technical_analysis import analyze_technicals
from app.options_analysis import analyze_options_chain
from app.news_sentiment import fetch_market_news_and_macro
from app.ai_engine import generate_market_signal, answer_jarvis_question
from app.risk_management import calculate_position_size
from app.paper_trading import (
    open_paper_trade, close_paper_trade, get_paper_portfolio_summary, run_walk_forward_backtest
)
from app.notifications import send_telegram_message, send_email_message
from app.scheduler import start_scheduler, run_analysis_cycle

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.get_effective_secret_key()
    init_db()
    start_scheduler()
    if settings.DEMO_MODE:
        await run_analysis_cycle(force_report_type="STARTUP_INIT")
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


class LoginRequest(BaseModel):
    password: str


class AskRequest(BaseModel):
    question: str
    language: str = "EN"


class PaperOrderRequest(BaseModel):
    symbol: str
    side: str
    quantity: int
    entry_price: float
    stop_loss: float
    target_price: float
    notes: str = ""


class PrefUpdateRequest(BaseModel):
    language: str = "BOTH"
    telegram_enabled: bool = True
    email_enabled: bool = False
    intraday_5m: bool = True
    breakout_alerts: bool = True
    reversal_alerts: bool = True
    eod_summary: bool = True


@app.get("/", response_class=HTMLResponse)
async def serve_dashboard():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.get("/api/health")
async def health_check():
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "demo_mode": settings.DEMO_MODE,
        "time_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "kite": get_kite_status(),
    }


@app.post("/api/login")
async def app_login(payload: LoginRequest, request: Request, response: Response):
    client_ip = request.client.host if request.client else "unknown"
    check_login_rate_limit(client_ip)

    if not settings.validate_password_configured():
        raise HTTPException(
            status_code=503,
            detail="APP_PASSWORD is not configured securely (minimum 8 characters required in Railway Variables)."
        )

    if not hmac.compare_digest(payload.password.encode("utf-8"), settings.APP_PASSWORD.encode("utf-8")):
        record_failed_login(client_ip)
        raise HTTPException(status_code=401, detail="Invalid JARVIS password.")

    clear_failed_logins(client_ip)
    token = create_session_token("owner")
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        key="jarvis_session",
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=86400 * 7,
    )
    return {"status": "ok"}


@app.get("/auth/zerodha/login")
async def zerodha_login_redirect():
    url = get_kite_login_url()
    if not url:
        raise HTTPException(status_code=400, detail="KITE_API_KEY is not configured in Railway Variables.")
    return RedirectResponse(url=url)


@app.get("/auth/zerodha/callback")
async def zerodha_callback(request_token: str = "", status: str = ""):
    if status != "success" or not request_token:
        return HTMLResponse(
            "<h3>Zerodha authentication cancelled or failed. <a href='/'>Return to JARVIS</a></h3>",
            status_code=400,
        )
    try:
        exchange_request_token(request_token)
        return RedirectResponse(url="/?kite=connected")
    except Exception as exc:
        return HTMLResponse(
            f"<h3>Authentication Error: {exc}</h3><a href='/'>Return to JARVIS</a>",
            status_code=500,
        )


@app.get("/api/dashboard", dependencies=[Depends(require_auth)])
async def get_full_dashboard(symbol: str = "NIFTY 50", timeframe: str = "5minute"):
    if symbol not in INDEX_CONFIG:
        symbol = "NIFTY 50"
    if timeframe not in ("5minute", "15minute", "30minute", "60minute", "day"):
        timeframe = "5minute"

    kite_status = get_kite_status()
    news = fetch_market_news_and_macro()

    try:
        overview = fetch_market_overview()
        df, _ = fetch_historical_candles(symbol, timeframe, days=5)
        tech = analyze_technicals(df, symbol, timeframe)
        raw_oc = fetch_raw_option_chain(symbol if symbol != "INDIA VIX" else "NIFTY 50")
        options = analyze_options_chain(raw_oc)

        vix_ltp = overview["indices"].get("INDIA VIX", {}).get("ltp", 14.0)
        signal = generate_market_signal(tech, options, news, vix_ltp=vix_ltp)

        latest_prices = {k: v["ltp"] for k, v in overview["indices"].items()}
        portfolio = get_paper_portfolio_summary(latest_prices)
        lot_size = INDEX_CONFIG.get(symbol, {}).get("lot", 1)
        sizing = calculate_position_size(portfolio["current_capital"], signal["entry_price"], signal["stop_loss"], lot_size)
        backtest = run_walk_forward_backtest(df)
        data_available = True
        unavailable_reason = ""
    except LiveMarketDataUnavailable as exc:
        data_available = False
        unavailable_reason = str(exc)
        overview = {"timestamp": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"), "source": "UNAVAILABLE", "indices": {}, "constituents": []}
        tech = None
        options = None
        signal = None
        portfolio = get_paper_portfolio_summary({})
        sizing = None
        backtest = None

    db = SessionLocal()
    try:
        history = db.query(SignalRecord).order_by(SignalRecord.id.desc()).limit(15).all()
        signal_history = [{
            "id": s.id,
            "time": s.timestamp.strftime("%Y-%m-%d %H:%M"),
            "symbol": s.symbol,
            "timeframe": s.timeframe,
            "direction": s.direction,
            "price": s.current_price,
            "entry": s.entry_price,
            "t1": s.target_1,
            "sl": s.stop_loss,
            "strength": s.strength,
        } for s in history]
        pref = db.query(NotificationPreference).filter_by(id=1).first()
        prefs_dict = {
            "language": pref.language,
            "telegram_enabled": pref.telegram_enabled,
            "email_enabled": pref.email_enabled,
            "intraday_5m": pref.intraday_5m,
            "breakout_alerts": pref.breakout_alerts,
            "reversal_alerts": pref.reversal_alerts,
            "eod_summary": pref.eod_summary,
        } if pref else {}
    finally:
        db.close()

    return {
        "data_available": data_available,
        "unavailable_reason": unavailable_reason,
        "kite_status": kite_status,
        "overview": overview,
        "technical": tech,
        "options": options,
        "news": news,
        "ai_signal": signal,
        "position_sizing": sizing,
        "paper_portfolio": portfolio,
        "backtest": backtest,
        "signal_history": signal_history,
        "preferences": prefs_dict,
    }


@app.post("/api/assistant/ask", dependencies=[Depends(require_auth)])
async def ask_assistant(payload: AskRequest):
    try:
        overview = fetch_market_overview()
        news = fetch_market_news_and_macro()
        vix = overview["indices"].get("INDIA VIX", {}).get("ltp", 14.0)

        n_df, _ = fetch_historical_candles("NIFTY 50", "5minute", days=5)
        n_tech = analyze_technicals(n_df, "NIFTY 50", "5minute")
        n_oc = analyze_options_chain(fetch_raw_option_chain("NIFTY 50"))
        n_sig = generate_market_signal(n_tech, n_oc, news, vix)

        b_df, _ = fetch_historical_candles("BANK NIFTY", "5minute", days=5)
        b_tech = analyze_technicals(b_df, "BANK NIFTY", "5minute")
        b_oc = analyze_options_chain(fetch_raw_option_chain("BANK NIFTY"))
        b_sig = generate_market_signal(b_tech, b_oc, news, vix)
    except LiveMarketDataUnavailable as exc:
        return {"reply": f"Live market data is currently unavailable ({exc}). Please tap 'Kite Login' first."}

    reply = await answer_jarvis_question(
        payload.question,
        payload.language,
        {
            "nifty_signal": n_sig,
            "bnf_signal": b_sig,
            "nifty_tech": n_tech,
            "nifty_oc": n_oc,
            "news": news,
        },
    )
    return {"reply": reply}


@app.post("/api/paper/order", dependencies=[Depends(require_auth)])
async def create_paper_order(payload: PaperOrderRequest):
    return open_paper_trade(
        payload.symbol, payload.side, payload.quantity,
        payload.entry_price, payload.stop_loss, payload.target_price, payload.notes
    )


@app.post("/api/paper/close/{trade_id}", dependencies=[Depends(require_auth)])
async def close_paper_order(trade_id: int, exit_price: float):
    return close_paper_trade(trade_id, exit_price, "CLOSED_MANUAL")


@app.post("/api/preferences", dependencies=[Depends(require_auth)])
async def update_preferences(payload: PrefUpdateRequest):
    db = SessionLocal()
    try:
        pref = db.query(NotificationPreference).filter_by(id=1).first()
        if pref:
            pref.language = payload.language
            pref.telegram_enabled = payload.telegram_enabled
            pref.email_enabled = payload.email_enabled
            pref.intraday_5m = payload.intraday_5m
            pref.breakout_alerts = payload.breakout_alerts
            pref.reversal_alerts = payload.reversal_alerts
            pref.eod_summary = payload.eod_summary
            db.commit()
        return {"status": "saved"}
    finally:
        db.close()


@app.post("/api/notifications/test", dependencies=[Depends(require_auth)])
async def test_notifications():
    tg = await send_telegram_message("🤖 JARVIS Test Alert: Your iPhone Telegram connection is active!")
    em = send_email_message("JARVIS Test Alert", "Your JARVIS Email notification channel is active.")
    return {"telegram_sent": tg, "email_sent": em}

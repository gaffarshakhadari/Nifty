import logging
from datetime import datetime, time as dtime
import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from app.config import get_settings
from app.database import SessionLocal, SignalRecord, NotificationPreference
from app.market_data import fetch_market_overview, fetch_historical_candles, fetch_raw_option_chain
from app.technical_analysis import analyze_technicals
from app.options_analysis import analyze_options_chain
from app.news_sentiment import fetch_market_news_and_macro
from app.ai_engine import generate_market_signal
from app.paper_trading import update_open_positions_mtm
from app.notifications import dispatch_alert

logger = logging.getLogger("jarvis.scheduler")
settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)

scheduler = AsyncIOScheduler(timezone=IST)

# Official NSE Holidays (Update annually)
NSE_HOLIDAYS_2026 = {
    "2026-01-26", "2026-03-03", "2026-03-26", "2026-03-31",
    "2026-04-03", "2026-04-14", "2026-05-01", "2026-05-28",
    "2026-06-26", "2026-09-14", "2026-10-02", "2026-10-20",
    "2026-11-10", "2026-11-24", "2026-12-25",
}


def is_nse_trading_day(dt: datetime) -> bool:
    if dt.weekday() >= 5:  # Saturday/Sunday
        return False
    if dt.strftime("%Y-%m-%d") in NSE_HOLIDAYS_2026:
        return False
    return True


async def run_analysis_cycle(force_report_type: str = ""):
    now_ist = datetime.now(IST)
    t = now_ist.time()

    if not force_report_type:
        if not is_nse_trading_day(now_ist):
            return
        if not (dtime(9, 0) <= t <= dtime(15, 35)):
            return

    overview = fetch_market_overview()
    latest_prices = {k: v["ltp"] for k, v in overview["indices"].items()}
    update_open_positions_mtm(latest_prices)

    news = fetch_market_news_and_macro()
    vix_ltp = overview["indices"].get("INDIA VIX", {}).get("ltp", 14.0)

    db = SessionLocal()
    try:
        pref = db.query(NotificationPreference).filter_by(id=1).first()

        for sym in ["NIFTY 50", "BANK NIFTY"]:
            df, _ = fetch_historical_candles(sym, "5minute", days=5)
            tech = analyze_technicals(df, sym, "5minute")
            raw_oc = fetch_raw_option_chain(sym)
            oc = analyze_options_chain(raw_oc)
            sig = generate_market_signal(tech, oc, news, vix_ltp=vix_ltp)

            exists = db.query(SignalRecord).filter_by(alert_hash=sig["alert_hash"]).first()
            if not exists:
                rec = SignalRecord(
                    symbol=sig["symbol"],
                    timeframe=sig["timeframe"],
                    direction=sig["direction"],
                    current_price=sig["current_price"],
                    entry_price=sig["entry_price"],
                    target_1=sig["target_1"],
                    target_2=sig["target_2"],
                    target_3=sig["target_3"],
                    stop_loss=sig["stop_loss"],
                    risk_reward=sig["risk_reward"],
                    strength=sig["strength"],
                    reasons=sig["reasons"],
                    invalidation=sig["invalidation"],
                    alert_hash=sig["alert_hash"],
                )
                db.add(rec)
                db.commit()

                if sig["direction"] != "NO_TRADE" and pref and pref.intraday_5m:
                    await dispatch_alert(sig, force_report_type or "5-MIN INTRADAY ALERT")
    except Exception as exc:
        logger.error(f"Scheduler cycle error: {exc}")
    finally:
        db.close()


def start_scheduler():
    if not scheduler.running:
        scheduler.add_job(run_analysis_cycle, "cron", minute="*/5", id="jarvis_5m_scan", replace_existing=True)
        scheduler.start()
        logger.info("JARVIS 5-minute IST market scheduler started.")

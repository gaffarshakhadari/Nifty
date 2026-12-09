import logging
from datetime import datetime
import pytz
from fastapi import Request, HTTPException
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from kiteconnect import KiteConnect
from app.config import get_settings
from app.database import SessionLocal, get_kv, set_kv

logger = logging.getLogger("jarvis.auth")
settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)

serializer = URLSafeTimedSerializer(settings.APP_SECRET_KEY)


def create_session_token(username: str = "owner") -> str:
    return serializer.dumps({"user": username, "ts": datetime.utcnow().isoformat()})


def verify_session_token(token: str, max_age: int = 86400 * 7) -> bool:
    if not token:
        return False
    try:
        data = serializer.loads(token, max_age=max_age)
        return data.get("user") == "owner"
    except (BadSignature, SignatureExpired):
        return False


def require_auth(request: Request):
    token = request.cookies.get("jarvis_session") or request.headers.get("X-Jarvis-Token", "")
    if not verify_session_token(token):
        raise HTTPException(status_code=401, detail="Unauthorized. Please login to JARVIS.")


def get_kite_login_url(base_url: str = "") -> str:
    if not settings.KITE_API_KEY:
        return ""
    kite = KiteConnect(api_key=settings.KITE_API_KEY)
    return kite.login_url()


def exchange_request_token(request_token: str) -> dict:
    if not settings.KITE_API_KEY or not settings.KITE_API_SECRET:
        raise ValueError("KITE_API_KEY or KITE_API_SECRET not configured in environment variables.")
    kite = KiteConnect(api_key=settings.KITE_API_KEY)
    data = kite.generate_session(request_token, api_secret=settings.KITE_API_SECRET)
    access_token = data["access_token"]
    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    today_ist = datetime.now(IST).strftime("%Y-%m-%d")

    db = SessionLocal()
    try:
        set_kv(db, "kite_access_token", access_token)
        set_kv(db, "kite_token_date", today_ist)
        set_kv(db, "kite_login_time", now_ist)
        set_kv(db, "kite_user_name", data.get("user_shortname", data.get("user_id", "Trader")))
    finally:
        db.close()

    logger.info("Zerodha Kite session successfully established.")
    return {
        "status": "connected",
        "user": data.get("user_shortname", "Zerodha User"),
        "login_time": now_ist,
    }


def get_kite_status() -> dict:
    db = SessionLocal()
    try:
        token = get_kv(db, "kite_access_token", "")
        token_date = get_kv(db, "kite_token_date", "")
        login_time = get_kv(db, "kite_login_time", "")
        user_name = get_kv(db, "kite_user_name", "")
    finally:
        db.close()

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")

    # Zerodha tokens expire around 6:00 AM IST next day
    is_valid_today = bool(token) and (token_date == today_str or (now_ist.hour < 6 and token_date != ""))

    if settings.DEMO_MODE and not is_valid_today:
        mode = "DEMO_MODE"
        connected = False
        message = "Running in Simulated Demo Mode (No live Kite token active today)."
    elif is_valid_today:
        mode = "LIVE_KITE"
        connected = True
        message = f"Connected to Zerodha Kite ({user_name}) since {login_time}."
    elif not settings.KITE_API_KEY:
        mode = "UNCONFIGURED"
        connected = False
        message = "KITE_API_KEY missing. Set environment variables or use Demo Mode."
    else:
        mode = "EXPIRED"
        connected = False
        message = "Daily Zerodha session expired. Tap 'Login with Zerodha' to refresh."

    return {
        "connected": connected,
        "mode": mode,
        "demo_mode": settings.DEMO_MODE,
        "has_api_key": bool(settings.KITE_API_KEY),
        "login_time": login_time,
        "user_name": user_name,
        "message": message,
    }

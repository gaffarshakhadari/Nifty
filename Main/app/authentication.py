import logging
import time
from collections import defaultdict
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

serializer = URLSafeTimedSerializer(settings.get_effective_secret_key())

# In-memory login rate limiter: IP -> list of failed timestamps
_FAILED_LOGINS = defaultdict(list)
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 300


def check_login_rate_limit(client_ip: str):
    now = time.time()
    recent = [ts for ts in _FAILED_LOGINS[client_ip] if now - ts < LOCKOUT_SECONDS]
    _FAILED_LOGINS[client_ip] = recent
    if len(recent) >= MAX_LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Please wait 5 minutes before trying again."
        )


def record_failed_login(client_ip: str):
    _FAILED_LOGINS[client_ip].append(time.time())


def clear_failed_logins(client_ip: str):
    _FAILED_LOGINS.pop(client_ip, None)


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
        raise HTTPException(status_code=401, detail="Unauthorized. Please unlock JARVIS.")


def get_kite_login_url() -> str:
    if not settings.KITE_API_KEY:
        return ""
    kite = KiteConnect(api_key=settings.KITE_API_KEY)
    return kite.login_url()


def exchange_request_token(request_token: str) -> dict:
    if not settings.KITE_API_KEY or not settings.KITE_API_SECRET:
        raise ValueError("KITE_API_KEY or KITE_API_SECRET is missing in Railway Variables.")
    kite = KiteConnect(api_key=settings.KITE_API_KEY)
    data = kite.generate_session(request_token, api_secret=settings.KITE_API_SECRET)
    access_token = data["access_token"]

    now_ist = datetime.now(IST)
    now_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
    today_str = now_ist.strftime("%Y-%m-%d")

    db = SessionLocal()
    try:
        set_kv(db, "kite_access_token", access_token)
        set_kv(db, "kite_token_date", today_str)
        set_kv(db, "kite_login_time", now_str)
        set_kv(db, "kite_user_name", data.get("user_shortname", data.get("user_id", "Zerodha Trader")))
    finally:
        db.close()

    # Never log the access_token itself
    logger.info("Zerodha Kite OAuth session established successfully.")
    return {
        "status": "connected",
        "user": data.get("user_shortname", "Zerodha User"),
        "login_time": now_str,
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

    # Zerodha tokens expire daily around 6:00 AM IST
    is_valid_today = bool(token) and (
        token_date == today_str or (now_ist.hour < 6 and token_date != "")
    )

    if is_valid_today and settings.KITE_API_KEY:
        mode = "LIVE_KITE"
        connected = True
        message = f"Live Zerodha Kite connected ({user_name}) since {login_time}."
    elif settings.DEMO_MODE:
        mode = "DEMO_MODE"
        connected = False
        message = "DEMO_MODE active: Showing simulated data."
    elif not settings.KITE_API_KEY or not settings.KITE_API_SECRET:
        mode = "UNCONFIGURED"
        connected = False
        message = "Live Mode enabled, but KITE_API_KEY / KITE_API_SECRET are missing in Railway."
    else:
        mode = "REAUTH_REQUIRED"
        connected = False
        message = "Daily Zerodha session expired or not logged in. Tap 'Kite Login' to authenticate."

    return {
        "connected": connected,
        "mode": mode,
        "demo_mode": settings.DEMO_MODE,
        "has_api_key": bool(settings.KITE_API_KEY),
        "redirect_url_configured": bool(settings.KITE_REDIRECT_URL),
        "login_time": login_time,
        "user_name": user_name,
        "message": message,
    }

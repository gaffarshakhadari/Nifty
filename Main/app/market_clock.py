from __future__ import annotations

import os
from datetime import date, datetime, time
import pytz

IST = pytz.timezone("Asia/Kolkata")

# Standard NSE Equity / F&O weekday holidays (extend via NSE_HOLIDAYS env var: YYYY-MM-DD,YYYY-MM-DD)
DEFAULT_NSE_HOLIDAYS: set[str] = {
    "2026-01-26",  # Republic Day
    "2026-03-03",  # Holi
    "2026-03-26",  # Shri Ram Navami
    "2026-03-31",  # Shri Mahavir Jayanti
    "2026-04-03",  # Good Friday
    "2026-04-14",  # Dr. Baba Saheb Ambedkar Jayanti
    "2026-05-01",  # Maharashtra Day
    "2026-05-28",  # Bakri Id
    "2026-06-26",  # Muharram
    "2026-09-14",  # Ganesh Chaturthi
    "2026-10-02",  # Mahatma Gandhi Jayanti
    "2026-10-20",  # Dussehra
    "2026-11-10",  # Diwali Balipratipada
    "2026-11-24",  # Prakash Gurpurb Sri Guru Nanak Dev
    "2026-12-25",  # Christmas
}


def get_nse_holidays() -> set[str]:
    extra = os.getenv("NSE_HOLIDAYS", "").strip()
    holidays = set(DEFAULT_NSE_HOLIDAYS)
    if extra:
        for item in extra.split(","):
            cleaned = item.strip()
            if cleaned:
                holidays.add(cleaned)
    return holidays


def get_nse_market_state(now_ist: datetime | None = None) -> dict[str, str | bool]:
    now = now_ist or datetime.now(IST)
    today_iso = now.date().isoformat()
    holidays = get_nse_holidays()

    if now.weekday() >= 5:
        return {
            "market_status": "MARKET CLOSED",
            "reason": "Weekend",
            "is_open": False,
            "is_pre_market": False,
            "session_date_ist": today_iso,
        }

    if today_iso in holidays:
        return {
            "market_status": "MARKET CLOSED",
            "reason": "NSE Holiday",
            "is_open": False,
            "is_pre_market": False,
            "session_date_ist": today_iso,
        }

    current_t = now.time()
    pre_open_start = time(9, 0, 0)
    market_open = time(9, 15, 0)
    market_close = time(15, 30, 0)

    if pre_open_start <= current_t < market_open:
        return {
            "market_status": "PRE-MARKET",
            "reason": "NSE Pre-Open Session (09:00 - 09:15 IST)",
            "is_open": False,
            "is_pre_market": True,
            "session_date_ist": today_iso,
        }

    if market_open <= current_t <= market_close:
        return {
            "market_status": "MARKET OPEN",
            "reason": "Regular Trading Session (09:15 - 15:30 IST)",
            "is_open": True,
            "is_pre_market": False,
            "session_date_ist": today_iso,
        }

    return {
        "market_status": "MARKET CLOSED",
        "reason": "Outside Market Hours",
        "is_open": False,
        "is_pre_market": False,
        "session_date_ist": today_iso,
    }

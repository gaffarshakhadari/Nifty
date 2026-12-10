import logging
import smtplib
from email.mime.text import MIMEText
import httpx
from app.config import get_settings
from app.database import SessionLocal, NotificationPreference

logger = logging.getLogger("jarvis.notify")
settings = get_settings()


def format_alert_message(signal: dict, alert_type: str, lang: str = "BOTH") -> str:
    en_text = (
        f"🤖 JARVIS {alert_type}\n"
        f"Instrument: {signal['symbol']} ({signal['timeframe']})\n"
        f"Price: {signal['current_price']} | Time: {signal['timestamp']}\n"
        f"Direction: {signal['direction']} ({signal['strength']})\n"
        f"Entry: {signal['entry_price']}\n"
        f"Targets: T1 {signal['target_1']} | T2 {signal['target_2']} | T3 {signal['target_3']}\n"
        f"Stop-Loss: {signal['stop_loss']} (R:R 1:{signal['risk_reward']})\n"
        f"Reason: {signal['reasons'][0]}\n"
        f"Invalidation: {signal['invalidation']}"
    )

    ta_text = (
        f"🤖 ஜார்விஸ் ({alert_type})\n"
        f"குறியீடு: {signal['symbol']} | விலை: {signal['current_price']}\n"
        f"திசை: {signal['direction']} ({signal['strength']})\n"
        f"Entry: {signal['entry_price']} | SL: {signal['stop_loss']}\n"
        f"இலக்குகள்: T1 {signal['target_1']} | T2 {signal['target_2']} | T3 {signal['target_3']}\n"
        f"காரணம்: {signal['reasons'][0]}"
    )

    if lang == "EN":
        return en_text
    if lang == "TA":
        return ta_text
    return f"{en_text}\n\n---\n\n{ta_text}"


async def send_telegram_message(text: str) -> bool:
    token = settings.TELEGRAM_BOT_TOKEN.strip()
    chat_id = settings.TELEGRAM_CHAT_ID.strip()

    if not token:
        logger.warning("Telegram BOT TOKEN missing")
        return False

    if not chat_id:
        logger.warning("Telegram CHAT ID missing")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": text
                }
            )

            data = r.json()

            if r.status_code == 200 and data.get("ok"):
                logger.info("Telegram message sent successfully")
                return True

            logger.warning(
                "Telegram API failed: HTTP %s, error code %s",
                r.status_code,
                data.get("error_code")
            )
            return False

    except Exception as exc:
        logger.warning(
            "Telegram send error: %s",
            type(exc).__name__
        )
        return False


def send_email_message(subject: str, body: str) -> bool:
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD or not settings.ALERT_EMAIL_TO:
        return False
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = settings.SMTP_USER
        msg["To"] = settings.ALERT_EMAIL_TO
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception as exc:
        logger.warning(f"Email send error: {exc}")
        return False


async def dispatch_alert(signal: dict, alert_type: str = "INTRADAY SIGNAL"):
    db = SessionLocal()
    try:
        pref = db.query(NotificationPreference).filter_by(id=1).first()
        if not pref:
            return
        text = format_alert_message(signal, alert_type, pref.language)
        if pref.telegram_enabled:
            await send_telegram_message(text)
        if pref.email_enabled:
            send_email_message(f"JARVIS {alert_type}: {signal['symbol']} ({signal['direction']})", text)
    finally:
        db.close()

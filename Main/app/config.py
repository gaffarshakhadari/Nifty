import os
from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    APP_NAME: str = "JARVIS AI Market System"
    APP_SECRET_KEY: str = os.getenv("APP_SECRET_KEY", "")
    APP_PASSWORD: str = os.getenv("APP_PASSWORD", "Gaffia@67")
    DEMO_MODE: bool = os.getenv("DEMO_MODE", "false").lower() in ("1", "false", "yes")

    DATABASE_URL: str = os.getenv("DATABASE_URL", "")

    KITE_API_KEY: str = os.getenv("o9p9d3bsiz4kvk4a", "").strip()
    KITE_API_SECRET: str = os.getenv("3n9gb61pwmn25x7urop8gk5ppyh2u1fs", "").strip()
    KITE_REDIRECT_URL: str = os.getenv("[https://nifty-production-42eda0d7.up.railway.app/auth/zerodha/callback](https://nifty-production-42eda0d7.up.railway.app/auth/zerodha/callback)", "").strip()

    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = os.getenv("SMTP_USER", "").strip()
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "").strip()
    ALERT_EMAIL_TO: str = os.getenv("ALERT_EMAIL_TO", "").strip()

    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()

    INITIAL_CAPITAL: float = float(os.getenv("INITIAL_CAPITAL", "100000"))
    MAX_RISK_PER_TRADE_PCT: float = float(os.getenv("MAX_RISK_PER_TRADE_PCT", "1.0"))
    MAX_DAILY_LOSS_PCT: float = float(os.getenv("MAX_DAILY_LOSS_PCT", "3.0"))

    TIMEZONE: str = "Asia/Kolkata"

    def get_effective_secret_key(self) -> str:
        if len(self.APP_SECRET_KEY) >= 16:
            return self.APP_SECRET_KEY
        if self.DEMO_MODE:
            return "demo-only-temporary-secret-key-change-in-prod"
        raise RuntimeError("SECURITY ERROR: APP_SECRET_KEY must be at least 16 characters when DEMO_MODE=false.")

    def validate_password_configured(self) -> bool:
        return len(self.APP_PASSWORD) >= 8

    class Config:
        env_file = ".env"
        extra = "ignore"


@lru_cache()
def get_settings() -> Settings:
    return Settings()

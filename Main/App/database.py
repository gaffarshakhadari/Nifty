import os
from datetime import datetime
from sqlalchemy import (
    create_engine, Column, Integer, String, Float, Boolean, DateTime, Text, JSON
)
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import get_settings

settings = get_settings()

def _get_db_url() -> str:
    url = settings.DATABASE_URL.strip()
    if url:
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return url
    os.makedirs("/app/data", exist_ok=True) if os.path.exists("/app") else os.makedirs("data", exist_ok=True)
    db_path = "/app/data/jarvis.db" if os.path.exists("/app") else "data/jarvis.db"
    return f"sqlite:///{db_path}"

DATABASE_URL = _get_db_url()
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class SystemKV(Base):
    __tablename__ = "system_kv"
    key = Column(String(128), primary_key=True, index=True)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SignalRecord(Base):
    __tablename__ = "signals"
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    symbol = Column(String(32), index=True)
    timeframe = Column(String(16))
    direction = Column(String(16))  # BULLISH, BEARISH, SIDEWAYS, NO_TRADE
    current_price = Column(Float)
    entry_price = Column(Float)
    target_1 = Column(Float)
    target_2 = Column(Float)
    target_3 = Column(Float)
    stop_loss = Column(Float)
    risk_reward = Column(Float)
    strength = Column(String(32))
    reasons = Column(JSON)
    invalidation = Column(Text)
    alert_hash = Column(String(64), unique=True, index=True)


class PaperTrade(Base):
    __tablename__ = "paper_trades"
    id = Column(Integer, primary_key=True, index=True)
    opened_at = Column(DateTime, default=datetime.utcnow)
    closed_at = Column(DateTime, nullable=True)
    symbol = Column(String(32), index=True)
    side = Column(String(8))  # BUY or SELL
    quantity = Column(Integer)
    entry_price = Column(Float)
    exit_price = Column(Float, nullable=True)
    stop_loss = Column(Float)
    target_price = Column(Float)
    status = Column(String(16), default="OPEN")  # OPEN, CLOSED_TP, CLOSED_SL, CLOSED_MANUAL
    gross_pnl = Column(Float, default=0.0)
    charges = Column(Float, default=0.0)
    net_pnl = Column(Float, default=0.0)
    notes = Column(Text, nullable=True)


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    id = Column(Integer, primary_key=True, default=1)
    language = Column(String(16), default="BOTH")  # EN, TA, BOTH
    telegram_enabled = Column(Boolean, default=True)
    email_enabled = Column(Boolean, default=False)
    pre_market = Column(Boolean, default=True)
    market_open = Column(Boolean, default=True)
    intraday_5m = Column(Boolean, default=True)
    breakout_alerts = Column(Boolean, default=True)
    reversal_alerts = Column(Boolean, default=True)
    eod_summary = Column(Boolean, default=True)
    min_interval_minutes = Column(Integer, default=5)


def init_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        pref = db.query(NotificationPreference).filter_by(id=1).first()
        if not pref:
            db.add(NotificationPreference(id=1))
            db.commit()
        cap = db.query(SystemKV).filter_by(key="paper_capital").first()
        if not cap:
            db.add(SystemKV(key="paper_capital", value=str(settings.INITIAL_CAPITAL)))
            db.commit()
    finally:
        db.close()


def get_kv(db, key: str, default: str = "") -> str:
    row = db.query(SystemKV).filter_by(key=key).first()
    return row.value if row and row.value is not None else default


def set_kv(db, key: str, value: str):
    row = db.query(SystemKV).filter_by(key=key).first()
    if row:
        row.value = value
        row.updated_at = datetime.utcnow()
    else:
        db.add(SystemKV(key=key, value=value))
    db.commit()

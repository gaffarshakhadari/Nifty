import logging
import time
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple
import numpy as np
import pandas as pd
import pytz
from kiteconnect import KiteConnect
from app.config import get_settings
from app.database import SessionLocal, get_kv
from app.authentication import get_kite_status

logger = logging.getLogger("jarvis.market_data")
settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)

INDEX_CONFIG = {
    "NIFTY 50": {"exchange": "NSE", "tradingsymbol": "NIFTY 50", "nfo_name": "NIFTY", "step": 50, "lot": 75, "base": 24350.0},
    "BANK NIFTY": {"exchange": "NSE", "tradingsymbol": "NIFTY BANK", "nfo_name": "BANKNIFTY", "step": 100, "lot": 30, "base": 52100.0},
    "FINNIFTY": {"exchange": "NSE", "tradingsymbol": "NIFTY FIN SERVICE", "nfo_name": "FINNIFTY", "step": 50, "lot": 65, "base": 23800.0},
    "INDIA VIX": {"exchange": "NSE", "tradingsymbol": "INDIA VIX", "nfo_name": None, "step": 1, "lot": 1, "base": 13.85},
}

CONSTITUENTS = [
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS",
    "LT", "SBIN", "AXISBANK", "BHARTIARTL", "KOTAKBANK"
]

_CACHE: Dict[str, Tuple[float, object]] = {}
_INSTRUMENTS_CACHE: Tuple[float, Optional[pd.DataFrame]] = (0.0, None)


class LiveMarketDataUnavailable(Exception):
    """Raised when DEMO_MODE is False and live Zerodha data cannot be fetched."""


def _get_cached(key: str, ttl: int):
    if key in _CACHE:
        ts, val = _CACHE[key]
        if time.time() - ts < ttl:
            return val
    return None


def _set_cached(key: str, val: object):
    _CACHE[key] = (time.time(), val)


def _get_kite_client() -> Optional[KiteConnect]:
    status = get_kite_status()
    if not status["connected"]:
        return None
    db = SessionLocal()
    try:
        token = get_kv(db, "kite_access_token", "")
    finally:
        db.close()
    if not token:
        return None
    kite = KiteConnect(api_key=settings.KITE_API_KEY)
    kite.set_access_token(token)
    return kite


def _get_nfo_instruments(kite: KiteConnect) -> pd.DataFrame:
    global _INSTRUMENTS_CACHE
    ts, df = _INSTRUMENTS_CACHE
    if df is not None and (time.time() - ts) < 3600 * 6:
        return df
    instruments = kite.instruments("NFO")
    df = pd.DataFrame(instruments)
    _INSTRUMENTS_CACHE = (time.time(), df)
    return df


def _generate_realistic_ohlcv(symbol: str, interval: str = "5minute", bars: int = 120) -> pd.DataFrame:
    """Used strictly when DEMO_MODE=true."""
    base = INDEX_CONFIG.get(symbol, {}).get("base", 1500.0)
    now = datetime.now(IST)
    bucket = int(now.timestamp() // 300)
    seed = abs(hash(f"{symbol}_{interval}_{bucket}")) % (2**32)
    rng = np.random.default_rng(seed)

    step_mins = {"5minute": 5, "15minute": 15, "30minute": 30, "60minute": 60, "day": 1440}.get(interval, 5)
    timestamps = [now - timedelta(minutes=step_mins * (bars - i)) for i in range(bars)]

    drift = rng.normal(0.00015, 0.0018, size=bars)
    prices = base * np.exp(np.cumsum(drift))
    opens = np.roll(prices, 1)
    opens[0] = base
    highs = np.maximum(opens, prices) * (1 + rng.uniform(0.0003, 0.0022, size=bars))
    lows = np.minimum(opens, prices) * (1 - rng.uniform(0.0003, 0.0022, size=bars))
    volumes = rng.integers(85000, 450000, size=bars)

    return pd.DataFrame({
        "date": timestamps,
        "open": np.round(opens, 2),
        "high": np.round(highs, 2),
        "low": np.round(lows, 2),
        "close": np.round(prices, 2),
        "volume": volumes,
    })


def fetch_historical_candles(symbol: str, interval: str = "5minute", days: int = 5) -> Tuple[pd.DataFrame, str]:
    cache_key = f"hist_{symbol}_{interval}"
    cached = _get_cached(cache_key, ttl=30)
    if cached is not None:
        return cached

    kite = _get_kite_client()
    if kite is not None:
        try:
            cfg = INDEX_CONFIG.get(symbol)
            q_key = f"{cfg['exchange']}:{cfg['tradingsymbol']}" if cfg else f"NSE:{symbol}"
            ltp_data = kite.ltp([q_key])
            token = ltp_data[q_key]["instrument_token"]

            to_dt = datetime.now(IST)
            from_dt = to_dt - timedelta(days=days if interval != "day" else 260)
            records = kite.historical_data(token, from_dt, to_dt, interval)
            df = pd.DataFrame(records)
            if not df.empty:
                result = (df, "LIVE_ZERODHA")
                _set_cached(cache_key, result)
                return result
        except Exception as exc:
            logger.error(f"Live Kite historical fetch failed for {symbol}: {exc}")
            if not settings.DEMO_MODE:
                raise LiveMarketDataUnavailable(f"Live historical data unavailable for {symbol}: {exc}")

    if not settings.DEMO_MODE:
        raise LiveMarketDataUnavailable("Live Mode is active, but Zerodha Kite is not authenticated today.")

    df = _generate_realistic_ohlcv(symbol, interval=interval, bars=150)
    result = (df, "SIMULATED_DEMO")
    _set_cached(cache_key, result)
    return result


def fetch_market_overview() -> dict:
    cached = _get_cached("market_overview", ttl=15)
    if cached is not None:
        return cached

    kite = _get_kite_client()
    now_str = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")

    if kite is not None:
        try:
            idx_keys = [f"{v['exchange']}:{v['tradingsymbol']}" for v in INDEX_CONFIG.values()]
            stock_keys = [f"NSE:{s}" for s in CONSTITUENTS]
            quotes = kite.quote(idx_keys + stock_keys)

            indices = {}
            for name, cfg in INDEX_CONFIG.items():
                k = f"{cfg['exchange']}:{cfg['tradingsymbol']}"
                q = quotes.get(k, {})
                ohlc = q.get("ohlc", {})
                last = q.get("last_price")
                if last is None:
                    continue
                prev_close = ohlc.get("close") or last
                chg = round(last - prev_close, 2)
                chg_pct = round((chg / prev_close) * 100, 2) if prev_close else 0.0
                indices[name] = {
                    "symbol": name,
                    "ltp": round(last, 2),
                    "change": chg,
                    "change_pct": chg_pct,
                    "open": ohlc.get("open", last),
                    "high": ohlc.get("high", last),
                    "low": ohlc.get("low", last),
                    "prev_close": prev_close,
                }

            stocks = []
            for s in CONSTITUENTS:
                q = quotes.get(f"NSE:{s}", {})
                ohlc = q.get("ohlc", {})
                last = q.get("last_price", 0.0)
                prev = ohlc.get("close") or last
                chg_pct = round(((last - prev) / prev) * 100, 2) if prev else 0.0
                stocks.append({
                    "symbol": s,
                    "ltp": round(last, 2),
                    "change_pct": chg_pct,
                    "volume": q.get("volume", 0),
                })

            payload = {
                "timestamp": now_str,
                "source": "LIVE_ZERODHA",
                "indices": indices,
                "constituents": stocks,
            }
            _set_cached("market_overview", payload)
            return payload
        except Exception as exc:
            logger.error(f"Live Kite quote fetch failed: {exc}")
            if not settings.DEMO_MODE:
                raise LiveMarketDataUnavailable(f"Live quotes unavailable from Zerodha Kite: {exc}")

    if not settings.DEMO_MODE:
        raise LiveMarketDataUnavailable("Live Mode is enabled. Please complete daily Zerodha Kite Login.")

    # Demo Mode simulation
    indices = {}
    for name, cfg in INDEX_CONFIG.items():
        df, _ = fetch_historical_candles(name, "5minute", days=2)
        last = float(df["close"].iloc[-1])
        prev_close = float(df["open"].iloc[0])
        chg = round(last - prev_close, 2)
        chg_pct = round((chg / prev_close) * 100, 2)
        indices[name] = {
            "symbol": name,
            "ltp": round(last, 2),
            "change": chg,
            "change_pct": chg_pct,
            "open": float(df["open"].iloc[0]),
            "high": float(df["high"].max()),
            "low": float(df["low"].min()),
            "prev_close": prev_close,
        }

    seed = int(datetime.now(IST).timestamp() // 60)
    rng = np.random.default_rng(seed)
    demo_bases = {
        "RELIANCE": 1295.0, "HDFCBANK": 1765.0, "ICICIBANK": 1310.0,
        "INFY": 1890.0, "TCS": 4180.0, "LT": 3640.0,
        "SBIN": 845.0, "AXISBANK": 1165.0, "BHARTIARTL": 1620.0, "KOTAKBANK": 1790.0
    }
    stocks = []
    for s, b in demo_bases.items():
        pct = float(np.round(rng.uniform(-1.8, 2.1), 2))
        stocks.append({
            "symbol": s,
            "ltp": round(b * (1 + pct / 100), 2),
            "change_pct": pct,
            "volume": int(rng.integers(500000, 4500000)),
        })

    payload = {
        "timestamp": now_str,
        "source": "SIMULATED_DEMO",
        "indices": indices,
        "constituents": stocks,
    }
    _set_cached("market_overview", payload)
    return payload


def fetch_raw_option_chain(index_name: str = "NIFTY 50") -> dict:
    cache_key = f"raw_oc_{index_name}"
    cached = _get_cached(cache_key, ttl=25)
    if cached is not None:
        return cached

    cfg = INDEX_CONFIG.get(index_name, INDEX_CONFIG["NIFTY 50"])
    overview = fetch_market_overview()
    spot = overview["indices"][index_name]["ltp"]
    step = cfg["step"]
    atm = round(spot / step) * step

    kite = _get_kite_client()
    if kite is not None and cfg["nfo_name"]:
        try:
            inst_df = _get_nfo_instruments(kite)
            opt_df = inst_df[
                (inst_df["name"] == cfg["nfo_name"]) &
                (inst_df["instrument_type"].isin(["CE", "PE"]))
            ].copy()
            opt_df["expiry_dt"] = pd.to_datetime(opt_df["expiry"])
            today = pd.Timestamp(datetime.now(IST).date())
            valid_expiries = sorted(opt_df[opt_df["expiry_dt"] >= today]["expiry_dt"].unique())
            if not valid_expiries:
                raise LiveMarketDataUnavailable(f"No active NFO expiries found for {index_name}.")

            nearest_expiry = valid_expiries[0]
            exp_str = nearest_expiry.strftime("%Y-%m-%d")
            chain_df = opt_df[
                (opt_df["expiry_dt"] == nearest_expiry) &
                (opt_df["strike"].between(atm - step * 10, atm + step * 10))
            ]
            symbols = [f"NFO:{ts}" for ts in chain_df["tradingsymbol"].tolist()]
            quotes = kite.quote(symbols)

            rows_map = {}
            for _, row in chain_df.iterrows():
                strike = float(row["strike"])
                otype = row["instrument_type"]
                q = quotes.get(f"NFO:{row['tradingsymbol']}", {})
                depth = q.get("depth", {})
                bid = depth.get("buy", [{}])[0].get("price", 0.0) if depth.get("buy") else 0.0
                ask = depth.get("sell", [{}])[0].get("price", 0.0) if depth.get("sell") else 0.0
                rows_map.setdefault(strike, {"strike": strike})[otype] = {
                    "tradingsymbol": row["tradingsymbol"],
                    "ltp": q.get("last_price", 0.0),
                    "oi": q.get("oi", 0),
                    "oi_change": q.get("oi", 0) - q.get("oi_day_low", q.get("oi", 0)),
                    "volume": q.get("volume", 0),
                    "bid": bid,
                    "ask": ask,
                }

            sorted_rows = [rows_map[k] for k in sorted(rows_map.keys())]
            res = {
                "index": index_name,
                "spot": spot,
                "atm": atm,
                "expiry": exp_str,
                "available_expiries": [e.strftime("%Y-%m-%d") for e in valid_expiries[:4]],
                "source": "LIVE_ZERODHA",
                "rows": sorted_rows,
            }
            _set_cached(cache_key, res)
            return res
        except Exception as exc:
            logger.error(f"Live option chain error for {index_name}: {exc}")
            if not settings.DEMO_MODE:
                raise LiveMarketDataUnavailable(f"Live option chain unavailable for {index_name}: {exc}")

    if not settings.DEMO_MODE:
        raise LiveMarketDataUnavailable("Live Mode active: Option chain requires active Zerodha Kite session.")

    # Demo Mode simulation
    now = datetime.now(IST)
    days_ahead = (3 - now.weekday()) % 7
    next_exp = (now + timedelta(days=days_ahead)).strftime("%Y-%m-%d")
    seed = abs(hash(f"oc_{index_name}_{int(now.timestamp() // 300)}")) % (2**32)
    rng = np.random.default_rng(seed)

    strikes = [atm + i * step for i in range(-10, 11)]
    rows = []
    for k in strikes:
        dist = (k - spot) / step
        ce_intrinsic = max(0.0, spot - k)
        pe_intrinsic = max(0.0, k - spot)
        time_val = max(4.0, (step * 0.42) * np.exp(-0.18 * abs(dist)))
        ce_ltp = round(ce_intrinsic + time_val * float(rng.uniform(0.92, 1.08)), 2)
        pe_ltp = round(pe_intrinsic + time_val * float(rng.uniform(0.92, 1.08)), 2)

        ce_oi = int(max(50000, (1400000 * np.exp(-0.12 * max(0, dist - 1))) * rng.uniform(0.8, 1.3)))
        pe_oi = int(max(50000, (1550000 * np.exp(-0.12 * max(0, -dist - 1))) * rng.uniform(0.8, 1.3)))
        ce_chg = int(ce_oi * rng.uniform(-0.12, 0.25))
        pe_chg = int(pe_oi * rng.uniform(-0.10, 0.28))

        rows.append({
            "strike": float(k),
            "CE": {
                "tradingsymbol": f"{cfg['nfo_name']}{int(k)}CE",
                "ltp": ce_ltp,
                "oi": ce_oi,
                "oi_change": ce_chg,
                "volume": int(ce_oi * rng.uniform(1.5, 4.0)),
                "bid": round(max(0.05, ce_ltp - 0.15), 2),
                "ask": round(ce_ltp + 0.15, 2),
            },
            "PE": {
                "tradingsymbol": f"{cfg['nfo_name']}{int(k)}PE",
                "ltp": pe_ltp,
                "oi": pe_oi,
                "oi_change": pe_chg,
                "volume": int(pe_oi * rng.uniform(1.5, 4.0)),
                "bid": round(max(0.05, pe_ltp - 0.15), 2),
                "ask": round(pe_ltp + 0.15, 2),
            },
        })

    res = {
        "index": index_name,
        "spot": spot,
        "atm": atm,
        "expiry": next_exp,
        "available_expiries": [next_exp],
        "source": "SIMULATED_DEMO",
        "rows": rows,
    }
    _set_cached(cache_key, res)
    return res

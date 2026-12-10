from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

import pytz

from app.config import logger, settings
from app.kite_service import KITE_SYMBOL_MAP, kite_manager
from app.market_clock import IST, get_nse_market_state


class MarketDataUnavailableError(RuntimeError):
    """Raised when DEMO_MODE=false and genuine Kite market data cannot be retrieved."""


_QUOTE_LOCK = threading.Lock()
_CACHED_INDICES_RESPONSE: dict[str, Any] | None = None
_CACHED_INDICES_TS: float = 0.0
_CACHED_SESSION_DATE: str | None = None
_LAST_SUCCESSFUL_UPDATE_IST: datetime | None = None

_CANDLE_LOCK = threading.Lock()
_CACHED_CANDLES: dict[str, tuple[float, dict[str, Any]]] = {}


def _format_ist(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M:%S %p IST")


def compute_safe_vwap(candles: list[dict[str, Any]]) -> float | None:
    """
    Computes intraday VWAP strictly from candles with positive traded volume.
    Returns None when valid traded volume is unavailable (e.g., NSE spot indices).
    Never returns 0.0 so zero VWAP is never used in trading signals.
    """
    if not candles:
        return None

    today_ist = datetime.now(IST).date()
    cum_pv = 0.0
    cum_vol = 0.0

    for bar in candles:
        raw_time = bar.get("time") or bar.get("date")
        if isinstance(raw_time, str):
            try:
                bar_dt = datetime.fromisoformat(raw_time).astimezone(IST)
                if bar_dt.date() != today_ist:
                    continue
            except ValueError:
                pass
        elif isinstance(raw_time, datetime):
            if raw_time.astimezone(IST).date() != today_ist:
                continue

        vol = float(bar.get("volume") or 0.0)
        if vol <= 0:
            continue

        high = float(bar.get("high") or 0.0)
        low = float(bar.get("low") or 0.0)
        close = float(bar.get("close") or 0.0)
        if high <= 0 or low <= 0 or close <= 0:
            continue

        typical_price = (high + low + close) / 3.0
        cum_pv += typical_price * vol
        cum_vol += vol

    if cum_vol <= 0:
        return None

    vwap = round(cum_pv / cum_vol, 2)
    return vwap if vwap > 0 else None


def resolve_feed_status() -> dict[str, Any]:
    """
    Determines LIVE, STALE, DISCONNECTED, or MARKET CLOSED based on actual Zerodha freshness.
    """
    now_ist = datetime.now(IST)
    market_state = get_nse_market_state(now_ist)
    conn = kite_manager.get_connection_status()

    if settings.DEMO_MODE:
        return {
            "feed_status": "DISCONNECTED" if not settings.DEMO_MODE else "SIMULATED_DEMO",
            "market_status": market_state["market_status"],
            "market_reason": market_state["reason"],
            "last_updated_ist": _format_ist(now_ist),
            "last_updated_iso": now_ist.isoformat(),
            "authenticated": True,
            "predictions_enabled": True,
            "error": None,
        }

    authenticated = bool(conn.get("authenticated"))
    if not authenticated:
        return {
            "feed_status": "DISCONNECTED",
            "market_status": market_state["market_status"],
            "market_reason": market_state["reason"],
            "last_updated_ist": _format_ist(_LAST_SUCCESSFUL_UPDATE_IST),
            "last_updated_iso": _LAST_SUCCESSFUL_UPDATE_IST.isoformat() if _LAST_SUCCESSFUL_UPDATE_IST else None,
            "authenticated": False,
            "predictions_enabled": False,
            "error": conn.get("error") or "Zerodha Kite session disconnected or expired.",
        }

    last_update = _LAST_SUCCESSFUL_UPDATE_IST
    if kite_manager.last_tick_at > 0:
        ws_dt = datetime.fromtimestamp(kite_manager.last_tick_at, tz=IST)
        if last_update is None or ws_dt > last_update:
            last_update = ws_dt

    if not market_state["is_open"]:
        return {
            "feed_status": "MARKET CLOSED",
            "market_status": market_state["market_status"],
            "market_reason": market_state["reason"],
            "last_updated_ist": _format_ist(last_update),
            "last_updated_iso": last_update.isoformat() if last_update else None,
            "authenticated": True,
            "predictions_enabled": False,
            "error": None,
        }

    # Market is OPEN: check freshness
    if last_update is None:
        return {
            "feed_status": "STALE",
            "market_status": market_state["market_status"],
            "market_reason": market_state["reason"],
            "last_updated_ist": None,
            "last_updated_iso": None,
            "authenticated": True,
            "predictions_enabled": False,
            "error": "Awaiting fresh market tick from Zerodha.",
        }

    age_seconds = (now_ist - last_update).total_seconds()
    is_fresh = age_seconds <= settings.TICK_STALE_SECONDS

    return {
        "feed_status": "LIVE" if is_fresh else "STALE",
        "market_status": market_state["market_status"],
        "market_reason": market_state["reason"],
        "last_updated_ist": _format_ist(last_update),
        "last_updated_iso": last_update.isoformat(),
        "age_seconds": round(age_seconds, 1),
        "authenticated": True,
        "predictions_enabled": is_fresh,
        "error": None if is_fresh else f"Market data stale ({int(age_seconds)}s old).",
    }


def get_live_indices() -> dict[str, Any]:
    global _CACHED_INDICES_RESPONSE, _CACHED_INDICES_TS, _CACHED_SESSION_DATE, _LAST_SUCCESSFUL_UPDATE_IST

    if settings.DEMO_MODE:
        raise MarketDataUnavailableError(
            "DEMO_MODE is true; simulated data is blocked from live market endpoints."
        )

    now_ist = datetime.now(IST)
    market_state = get_nse_market_state(now_ist)
    conn_state = kite_manager.get_connection_status()

    if not conn_state["authenticated"] or not kite_manager.kite:
        raise MarketDataUnavailableError(
            conn_state.get("error") or "Zerodha session disconnected or expired."
        )

    now_mono = time.monotonic()

    with _QUOTE_LOCK:
        # Outside market hours: serve cached closing snapshot for today to avoid unnecessary API calls
        if (
            not market_state["is_open"]
            and _CACHED_INDICES_RESPONSE is not None
            and _CACHED_SESSION_DATE == market_state["session_date_ist"]
        ):
            refreshed_meta = resolve_feed_status()
            return {
                **_CACHED_INDICES_RESPONSE,
                **refreshed_meta,
            }

        # During market hours: enforce 1.5s rate-limit guard against overlapping requests
        if (
            market_state["is_open"]
            and _CACHED_INDICES_RESPONSE is not None
            and (now_mono - _CACHED_INDICES_TS) < 1.5
        ):
            refreshed_meta = resolve_feed_status()
            return {
                **_CACHED_INDICES_RESPONSE,
                **refreshed_meta,
            }

        if market_state["is_open"] and not conn_state["websocket_connected"]:
            kite_manager.start_websocket()

        try:
            symbols = list(KITE_SYMBOL_MAP.values())
            rest_quotes = kite_manager.kite.quote(symbols)
        except Exception as exc:
            kite_manager.last_error = f"Kite REST quote failed: {type(exc).__name__}"
            logger.error("Kite REST quote error: %s", type(exc).__name__)
            raise MarketDataUnavailableError(kite_manager.last_error) from exc

        indices_payload: dict[str, Any] = {}
        now_wall = time.time()

        for display_name, kite_sym in KITE_SYMBOL_MAP.items():
            token = kite_manager.index_tokens.get(display_name)
            ws_tick = kite_manager.live_ticks.get(token) if token else None
            q = rest_quotes.get(kite_sym)

            if not q and not ws_tick:
                raise MarketDataUnavailableError(
                    f"DATA UNAVAILABLE: No live quote returned for {kite_sym}"
                )

            use_ws = (
                market_state["is_open"]
                and ws_tick is not None
                and (now_wall - ws_tick.get("_received_at", 0)) <= settings.TICK_STALE_SECONDS
            )

            ltp = float(ws_tick["last_price"]) if use_ws else float(q["last_price"])
            ohlc = (ws_tick.get("ohlc") if use_ws else None) or q.get("ohlc") or {}
            prev_close = float(ohlc.get("close") or ltp)
            net_change = round(ltp - prev_close, 2)
            pct_change = round((net_change / prev_close) * 100, 2) if prev_close else 0.0

            # Spot indices typically have 0 traded volume on NSE; never return 0.0 as VWAP
            raw_vol = int((ws_tick.get("volume_traded") if use_ws else None) or q.get("volume") or 0)
            raw_avg = float((ws_tick.get("average_traded_price") if use_ws else None) or q.get("average_price") or 0.0)
            vwap_val = round(raw_avg, 2) if (raw_vol > 0 and raw_avg > 0) else None

            indices_payload[display_name] = {
                "instrument_token": token,
                "symbol": kite_sym,
                "ltp": ltp,
                "change": net_change,
                "change_pct": pct_change,
                "ohlc": ohlc,
                "volume": raw_vol if raw_vol > 0 else None,
                "vwap": vwap_val,
                "vwap_display": f"{vwap_val:.2f}" if vwap_val is not None else "N/A",
                "source": "WEBSOCKET" if use_ws else "KITE_REST_QUOTE",
            }

        _LAST_SUCCESSFUL_UPDATE_IST = datetime.now(IST)
        feed_meta = resolve_feed_status()

        response_obj = {
            "mode": "LIVE_ZERODHA",
            "status": feed_meta["feed_status"],
            **feed_meta,
            "indices": indices_payload,
        }
        _CACHED_INDICES_RESPONSE = response_obj
        _CACHED_INDICES_TS = time.monotonic()
        _CACHED_SESSION_DATE = market_state["session_date_ist"]
        return response_obj


def get_5min_candles(symbol_name: str = "NIFTY 50", days: int = 3) -> dict[str, Any]:
    if settings.DEMO_MODE:
        raise MarketDataUnavailableError("DEMO_MODE is enabled; live candles unavailable.")

    if not kite_manager.kite or not kite_manager.access_token:
        raise MarketDataUnavailableError(
            kite_manager.last_error or "Kite login required for historical OHLC."
        )

    normalized = symbol_name.upper().strip()
    token = kite_manager.index_tokens.get(normalized)
    if not token:
        raise MarketDataUnavailableError(f"Unknown index symbol: {symbol_name}")

    now_ist = datetime.now(IST)
    market_state = get_nse_market_state(now_ist)
    # Cache candles for 15s during market hours, 5 minutes when market is closed
    cache_ttl = 15.0 if market_state["is_open"] else 300.0
    cache_key = f"{normalized}:{days}"

    with _CANDLE_LOCK:
        cached = _CACHED_CANDLES.get(cache_key)
        if cached and (time.monotonic() - cached[0]) < cache_ttl:
            return cached[1]

        from_dt = now_ist - timedelta(days=max(1, min(days, 15)))
        try:
            raw_candles = kite_manager.kite.historical_data(
                instrument_token=token,
                from_date=from_dt,
                to_date=now_ist,
                interval="5minute",
                continuous=False,
                oi=False,
            )
        except Exception as exc:
            msg = f"Historical 5-min OHLC unavailable for {normalized}: {type(exc).__name__}"
            logger.error(msg)
            raise MarketDataUnavailableError(msg) from exc

        if not raw_candles:
            raise MarketDataUnavailableError(
                f"DATA UNAVAILABLE: Zerodha returned 0 candles for {normalized}"
            )

        formatted = [
            {
                "time": c["date"].isoformat() if hasattr(c["date"], "isoformat") else str(c["date"]),
                "open": float(c["open"]),
                "high": float(c["high"]),
                "low": float(c["low"]),
                "close": float(c["close"]),
                "volume": int(c.get("volume", 0)),
            }
            for c in raw_candles
        ]

        vwap = compute_safe_vwap(formatted)

        payload = {
            "mode": "LIVE_ZERODHA",
            "status": market_state["market_status"],
            "symbol": normalized,
            "interval": "5minute",
            "count": len(formatted),
            "vwap": vwap,
            "vwap_display": f"{vwap:.2f}" if vwap is not None else "N/A",
            "candles": formatted,
        }
        _CACHED_CANDLES[cache_key] = (time.monotonic(), payload)
        return payload


def evaluate_signal_validity(prediction: dict[str, Any] | None) -> dict[str, Any]:
    """
    Ensures outdated or after-hours AI predictions never appear as active trading signals.
    """
    market_state = get_nse_market_state()
    if not prediction:
        return {
            "active": False,
            "signal": "NO ACTIVE SIGNAL",
            "status_label": market_state["market_status"],
            "reason": "No signal generated for current session.",
        }

    pred_date = prediction.get("session_date_ist")
    is_same_session = pred_date == market_state["session_date_ist"]

    if not market_state["is_open"] or not is_same_session:
        return {
            **prediction,
            "active": False,
            "signal": "INACTIVE (MARKET CLOSED)",
            "original_signal": prediction.get("signal"),
            "status_label": "EXPIRED AFTER MARKET CLOSE",
            "reason": f"Signal expired ({market_state['reason']}). Active signals resume at 09:15 AM IST.",
        }

    # Ensure zero VWAP was never used in signal logic
    if prediction.get("vwap") == 0:
        prediction["vwap"] = None
        prediction["vwap_display"] = "N/A"

    return {
        **prediction,
        "active": True,
        "status_label": "ACTIVE LIVE SIGNAL",
    }

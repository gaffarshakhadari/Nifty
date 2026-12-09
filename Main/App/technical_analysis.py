import numpy as np
import pandas as pd


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50.0)


def compute_macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift(1)).abs()
    low_close = (df["low"] - df["close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, min_periods=period, adjust=False).mean().bfill()


def compute_supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0):
    atr = compute_atr(df, period)
    hl2 = (df["high"] + df["low"]) / 2.0
    upperband = hl2 + (multiplier * atr)
    lowerband = hl2 - (multiplier * atr)

    supertrend = pd.Series(index=df.index, dtype=float)
    direction = pd.Series(index=df.index, dtype=int)  # 1 = Bullish, -1 = Bearish

    supertrend.iloc[0] = lowerband.iloc[0]
    direction.iloc[0] = 1

    for i in range(1, len(df)):
        curr_close = df["close"].iloc[i]
        prev_st = supertrend.iloc[i - 1]
        prev_dir = direction.iloc[i - 1]

        ub = upperband.iloc[i]
        lb = lowerband.iloc[i]

        if prev_dir == 1:
            lb = max(lb, prev_st)
            if curr_close < lb:
                direction.iloc[i] = -1
                supertrend.iloc[i] = ub
            else:
                direction.iloc[i] = 1
                supertrend.iloc[i] = lb
        else:
            ub = min(ub, prev_st)
            if curr_close > ub:
                direction.iloc[i] = 1
                supertrend.iloc[i] = lb
            else:
                direction.iloc[i] = -1
                supertrend.iloc[i] = ub

    return supertrend, direction


def detect_candlestick_patterns(df: pd.DataFrame) -> list:
    if len(df) < 3:
        return []
    patterns = []
    c0 = df.iloc[-1]
    c1 = df.iloc[-2]

    body0 = abs(c0["close"] - c0["open"])
    rng0 = max(c0["high"] - c0["low"], 0.01)
    upper_wick = c0["high"] - max(c0["open"], c0["close"])
    lower_wick = min(c0["open"], c0["close"]) - c0["low"]

    if body0 / rng0 < 0.12:
        patterns.append("Doji (Indecision)")
    if lower_wick > body0 * 2.2 and upper_wick < body0 * 0.6:
        patterns.append("Hammer / Bullish Pin Bar")
    if upper_wick > body0 * 2.2 and lower_wick < body0 * 0.6:
        patterns.append("Shooting Star / Bearish Rejection")

    # Engulfing
    if c1["close"] < c1["open"] and c0["close"] > c0["open"]:
        if c0["close"] > c1["open"] and c0["open"] < c1["close"]:
            patterns.append("Bullish Engulfing")
    elif c1["close"] > c1["open"] and c0["close"] < c0["open"]:
        if c0["close"] < c1["open"] and c0["open"] > c1["close"]:
            patterns.append("Bearish Engulfing")

    return patterns if patterns else ["Standard Price Action"]


def analyze_technicals(df: pd.DataFrame, symbol: str, timeframe: str) -> dict:
    work = df.copy().reset_index(drop=True)
    close = work["close"]

    work["ema9"] = close.ewm(span=9, adjust=False).mean()
    work["ema20"] = close.ewm(span=20, adjust=False).mean()
    work["ema50"] = close.ewm(span=50, adjust=False).mean()
    work["ema200"] = close.ewm(span=200, adjust=False).mean()

    typical_price = (work["high"] + work["low"] + work["close"]) / 3.0
    cum_vol = work["volume"].cumsum().replace(0, 1)
    work["vwap"] = (typical_price * work["volume"]).cumsum() / cum_vol

    work["rsi"] = compute_rsi(close, 14)
    macd_line, sig_line, hist = compute_macd(close)
    work["macd"] = macd_line
    work["macd_signal"] = sig_line
    work["macd_hist"] = hist

    bb_mid = close.rolling(20).mean().bfill()
    bb_std = close.rolling(20).std().fillna(0)
    work["bb_upper"] = bb_mid + 2 * bb_std
    work["bb_lower"] = bb_mid - 2 * bb_std

    work["atr"] = compute_atr(work, 14)
    st_val, st_dir = compute_supertrend(work, 10, 3.0)
    work["supertrend"] = st_val
    work["st_dir"] = st_dir

    last = work.iloc[-1]
    price = float(last["close"])

    # Swing High/Low (last 60 bars) for Support, Resistance, Fibonacci & Breakout
    recent = work.tail(60)
    swing_high = float(recent["high"].max())
    swing_low = float(recent["low"].min())
    diff = max(swing_high - swing_low, 1.0)

    fib_levels = {
        "0.0% (High)": round(swing_high, 2),
        "23.6%": round(swing_high - 0.236 * diff, 2),
        "38.2%": round(swing_high - 0.382 * diff, 2),
        "50.0%": round(swing_high - 0.500 * diff, 2),
        "61.8%": round(swing_high - 0.618 * diff, 2),
        "100.0% (Low)": round(swing_low, 2),
    }

    # Standard Pivot Points from previous bar/session window
    prev_slice = work.iloc[-25:-1] if len(work) > 25 else work.iloc[:-1]
    p_high = float(prev_slice["high"].max())
    p_low = float(prev_slice["low"].min())
    p_close = float(prev_slice["close"].iloc[-1])
    pivot = (p_high + p_low + p_close) / 3.0
    r1 = 2 * pivot - p_low
    s1 = 2 * pivot - p_high
    r2 = pivot + (p_high - p_low)
    s2 = pivot - (p_high - p_low)

    # Breakout / Breakdown & Volume confirmation
    avg_vol = float(work["volume"].tail(20).mean())
    curr_vol = float(last["volume"])
    vol_ratio = round(curr_vol / max(avg_vol, 1.0), 2)
    prior_20_high = float(work["high"].iloc[-21:-1].max()) if len(work) > 21 else swing_high
    prior_20_low = float(work["low"].iloc[-21:-1].min()) if len(work) > 21 else swing_low

    breakout_status = "NONE"
    if price > prior_20_high and vol_ratio >= 1.15:
        breakout_status = "CONFIRMED_BREAKOUT"
    elif price < prior_20_low and vol_ratio >= 1.15:
        breakout_status = "CONFIRMED_BREAKDOWN"
    elif price > prior_20_high:
        breakout_status = "UNCONFIRMED_BREAKOUT_LOW_VOL"
    elif price < prior_20_low:
        breakout_status = "UNCONFIRMED_BREAKDOWN_LOW_VOL"

    # Trend & Momentum Score (-100 to +100)
    score = 0
    score += 15 if price > last["ema9"] else -15
    score += 15 if price > last["ema20"] else -15
    score += 15 if price > last["ema50"] else -15
    score += 10 if price > last["ema200"] else -10
    score += 15 if price > last["vwap"] else -15
    score += 15 if int(last["st_dir"]) == 1 else -15
    score += 15 if last["macd_hist"] > 0 else -15

    if score >= 35:
        trend = "BULLISH"
    elif score <= -35:
        trend = "BEARISH"
    else:
        trend = "SIDEWAYS"

    candles_out = []
    for _, r in work.tail(60).iterrows():
        t_val = r["date"]
        t_str = t_val.strftime("%H:%M") if hasattr(t_val, "strftime") else str(t_val)[-8:-3]
        candles_out.append({
            "time": t_str,
            "open": round(float(r["open"]), 2),
            "high": round(float(r["high"]), 2),
            "low": round(float(r["low"]), 2),
            "close": round(float(r["close"]), 2),
            "volume": int(r["volume"]),
            "ema20": round(float(r["ema20"]), 2),
            "ema50": round(float(r["ema50"]), 2),
            "vwap": round(float(r["vwap"]), 2),
        })

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "price": round(price, 2),
        "trend": trend,
        "momentum_score": score,
        "indicators": {
            "rsi_14": round(float(last["rsi"]), 2),
            "macd": round(float(last["macd"]), 2),
            "macd_signal": round(float(last["macd_signal"]), 2),
            "macd_hist": round(float(last["macd_hist"]), 2),
            "ema_9": round(float(last["ema9"]), 2),
            "ema_20": round(float(last["ema20"]), 2),
            "ema_50": round(float(last["ema50"]), 2),
            "ema_200": round(float(last["ema200"]), 2),
            "vwap": round(float(last["vwap"]), 2),
            "bb_upper": round(float(last["bb_upper"]), 2),
            "bb_lower": round(float(last["bb_lower"]), 2),
            "atr_14": round(float(last["atr"]), 2),
            "supertrend": round(float(last["supertrend"]), 2),
            "supertrend_signal": "BULLISH" if int(last["st_dir"]) == 1 else "BEARISH",
        },
        "levels": {
            "support_1": round(s1, 2),
            "support_2": round(s2, 2),
            "pivot": round(pivot, 2),
            "resistance_1": round(r1, 2),
            "resistance_2": round(r2, 2),
            "swing_high": round(swing_high, 2),
            "swing_low": round(swing_low, 2),
            "fibonacci": fib_levels,
        },
        "volume_ratio": vol_ratio,
        "breakout_status": breakout_status,
        "candlestick_patterns": detect_candlestick_patterns(work),
        "candles": candles_out,
    }

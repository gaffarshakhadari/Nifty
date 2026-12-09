import hashlib
import logging
from datetime import datetime
import httpx
import pytz
from app.config import get_settings

logger = logging.getLogger("jarvis.ai")
settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)


def generate_market_signal(tech: dict, options: dict, news: dict, vix_ltp: float = 14.0) -> dict:
    """
    Deterministic multi-factor AI scoring engine combining Technicals, Options Chain, VIX & News.
    Never fabricates uncalibrated win probabilities; enforces strict NO_TRADE filters.
    """
    symbol = tech["symbol"]
    timeframe = tech["timeframe"]
    price = float(tech["price"])
    atr = max(float(tech["indicators"]["atr_14"]), price * 0.002)
    rsi = float(tech["indicators"]["rsi_14"])
    st_dir = tech["indicators"]["supertrend_signal"]
    vwap = float(tech["indicators"]["vwap"])
    pcr = float(options["pcr"])
    max_pain = float(options["max_pain"])
    oi_sup = float(options["oi_support"])
    oi_res = float(options["oi_resistance"])

    reasons = []
    bull_pts = 0
    bear_pts = 0

    # 1. Trend & EMA Alignment
    if tech["trend"] == "BULLISH":
        bull_pts += 2
        reasons.append(f"Trend & EMA alignment is BULLISH (Score: {tech['momentum_score']}).")
    elif tech["trend"] == "BEARISH":
        bear_pts += 2
        reasons.append(f"Trend & EMA alignment is BEARISH (Score: {tech['momentum_score']}).")
    else:
        reasons.append("Moving averages show mixed/sideways price structure.")

    # 2. VWAP & Supertrend
    if price > vwap and st_dir == "BULLISH":
        bull_pts += 2
        reasons.append(f"Price ({price}) trading above VWAP ({vwap}) with Bullish Supertrend.")
    elif price < vwap and st_dir == "BEARISH":
        bear_pts += 2
        reasons.append(f"Price ({price}) trading below VWAP ({vwap}) with Bearish Supertrend.")

    # 3. RSI Momentum & Exhaustion Guard
    if 55 <= rsi <= 72:
        bull_pts += 1
        reasons.append(f"RSI ({rsi}) shows healthy upward momentum without extreme overbought exhaustion.")
    elif 28 <= rsi <= 45:
        bear_pts += 1
        reasons.append(f"RSI ({rsi}) shows downward momentum without extreme oversold exhaustion.")
    elif rsi > 75:
        reasons.append(f"Caution: RSI ({rsi}) is overbought; chasing longs carries pullback risk.")
    elif rsi < 25:
        reasons.append(f"Caution: RSI ({rsi}) is oversold; chasing shorts carries bounce risk.")

    # 4. Options Chain PCR & OI Structure
    if pcr >= 1.15:
        bull_pts += 2
        reasons.append(f"Options PCR is {pcr} with strong Put OI support at {oi_sup}.")
    elif pcr <= 0.80:
        bear_pts += 2
        reasons.append(f"Options PCR is {pcr} with heavy Call OI resistance at {oi_res}.")
    else:
        reasons.append(f"Options PCR ({pcr}) is balanced around Max Pain {max_pain}.")

    # 5. News Sentiment
    if news.get("overall_sentiment") == "BULLISH":
        bull_pts += 1
        reasons.append("Market news headlines lean positive.")
    elif news.get("overall_sentiment") == "BEARISH":
        bear_pts += 1
        reasons.append("Market news headlines lean cautious/bearish.")

    # Decision & NO_TRADE Filter
    net_diff = bull_pts - bear_pts
    if vix_ltp > 24.0:
        direction = "NO_TRADE"
        strength = "HIGH VOLATILITY BLOCK"
        reasons.insert(0, f"NO TRADE: India VIX ({vix_ltp}) exceeds safe threshold (24.0).")
    elif abs(net_diff) < 2:
        direction = "NO_TRADE"
        strength = "LOW CONVICTION / CHOPPY"
        reasons.insert(0, "NO TRADE: Conflicting technical and options signals; wait for clean breakout.")
    elif net_diff >= 2:
        direction = "BULLISH"
        strength = "STRONG" if net_diff >= 4 else "MODERATE"
    else:
        direction = "BEARISH"
        strength = "STRONG" if net_diff <= -4 else "MODERATE"

    # Conditional Levels
    if direction == "BULLISH":
        entry = round(price + 0.15 * atr, 2)
        sl = round(entry - 1.2 * atr, 2)
        t1 = round(entry + 1.5 * atr, 2)
        t2 = round(entry + 2.5 * atr, 2)
        t3 = round(entry + 3.5 * atr, 2)
        invalidation = f"Invalidated if {symbol} closes below {sl} or breaks below VWAP ({vwap}) with rising volume."
    elif direction == "BEARISH":
        entry = round(price - 0.15 * atr, 2)
        sl = round(entry + 1.2 * atr, 2)
        t1 = round(entry - 1.5 * atr, 2)
        t2 = round(entry - 2.5 * atr, 2)
        t3 = round(entry - 3.5 * atr, 2)
        invalidation = f"Invalidated if {symbol} closes above {sl} or reclaims VWAP ({vwap}) with strong buying."
    else:
        entry = round(price, 2)
        sl = round(price - atr, 2)
        t1 = round(tech["levels"]["resistance_1"], 2)
        t2 = round(tech["levels"]["resistance_2"], 2)
        t3 = round(tech["levels"]["swing_high"], 2)
        invalidation = f"Range-bound between Support {tech['levels']['support_1']} and Resistance {tech['levels']['resistance_1']}."

    risk = max(abs(entry - sl), 0.05)
    reward = abs(t2 - entry)
    rr_ratio = round(reward / risk, 2)

    now_ist = datetime.now(IST)
    bucket_str = now_ist.strftime("%Y-%m-%d %H")
    alert_hash = hashlib.sha256(f"{symbol}_{timeframe}_{direction}_{bucket_str}".encode()).hexdigest()[:24]

    return {
        "timestamp": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "symbol": symbol,
        "timeframe": timeframe,
        "direction": direction,
        "current_price": price,
        "entry_price": entry,
        "target_1": t1,
        "target_2": t2,
        "target_3": t3,
        "stop_loss": sl,
        "risk_reward": rr_ratio,
        "strength": strength,
        "reasons": reasons,
        "invalidation": invalidation,
        "alert_hash": alert_hash,
        "disclaimer": "Educational & analytical simulation only. Markets carry risk; no guaranteed outcomes.",
    }


async def answer_jarvis_question(question: str, lang: str, context_bundle: dict) -> str:
    """Answers user questions in English or Tamil using live JARVIS market telemetry (+ optional Gemini API)."""
    q_lower = question.lower().strip()
    nifty = context_bundle["nifty_signal"]
    bnf = context_bundle["bnf_signal"]
    nifty_tech = context_bundle["nifty_tech"]
    nifty_oc = context_bundle["nifty_oc"]
    news = context_bundle["news"]

    # Optional external Gemini API if user configured GEMINI_API_KEY
    if settings.GEMINI_API_KEY:
        try:
            prompt = (
                f"You are JARVIS, a disciplined Indian stock market AI assistant. "
                f"Answer concisely in {'Tamil' if lang == 'TA' else 'English'}. "
                f"Never guarantee profits. Use ONLY this real data:\n"
                f"NIFTY 50: {nifty}\nBANK NIFTY: {bnf}\n"
                f"NIFTY Levels: {nifty_tech['levels']}\n"
                f"NIFTY Options: PCR={nifty_oc['pcr']}, MaxPain={nifty_oc['max_pain']}, "
                f"OI Support={nifty_oc['oi_support']}, OI Resistance={nifty_oc['oi_resistance']}\n"
                f"News Sentiment: {news['overall_sentiment']}\n\nUser Question: {question}"
            )
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={settings.GEMINI_API_KEY}"
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    if text:
                        return text.strip()
        except Exception as exc:
            logger.warning(f"Optional Gemini API fallback to local engine: {exc}")

    # Built-in Zero-Cost Bilingual Intelligence Engine
    is_tamil = (lang == "TA") or any("\u0b80" <= ch <= "\u0bff" for ch in question)

    if "bank" in q_lower or "பேங்க்" in q_lower:
        s = bnf
        if is_tamil:
            return (
                f"BANK NIFTY தற்போது {s['current_price']} புள்ளிகளில் உள்ளது. "
                f"சந்தை போக்கு: {s['direction']} ({s['strength']}). "
                f"Entry: {s['entry_price']}, Target 1: {s['target_1']}, Stop-Loss: {s['stop_loss']}. "
                f"காரணம்: {s['reasons'][0]}"
            )
        return (
            f"BANK NIFTY is at {s['current_price']}. Outlook: {s['direction']} ({s['strength']}). "
            f"Conditional Entry: {s['entry_price']}, Target 1: {s['target_1']}, Stop-Loss: {s['stop_loss']}. "
            f"Key driver: {s['reasons'][0]}"
        )

    if "option" in q_lower or "pcr" in q_lower or "chain" in q_lower or "ஆப்ஷன்" in q_lower:
        if is_tamil:
            return (
                f"NIFTY Options (Expiry: {nifty_oc['expiry']}): PCR {nifty_oc['pcr']} ஆக உள்ளது ({nifty_oc['options_bias']}). "
                f"Max Pain: {nifty_oc['max_pain']}, முக்கிய Resistance (Call OI): {nifty_oc['oi_resistance']}, "
                f"முக்கிய Support (Put OI): {nifty_oc['oi_support']}, ATM IV: {nifty_oc['atm_iv']}%."
            )
        return (
            f"NIFTY Option Chain (Expiry {nifty_oc['expiry']}): PCR is {nifty_oc['pcr']} ({nifty_oc['options_bias']}). "
            f"Max Pain sits at {nifty_oc['max_pain']}, strongest Call OI Resistance is at {nifty_oc['oi_resistance']}, "
            f"and strongest Put OI Support is at {nifty_oc['oi_support']}. ATM IV is {nifty_oc['atm_iv']}%."
        )

    if "support" in q_lower or "resistance" in q_lower or "level" in q_lower or "சப்போர்ட்" in q_lower:
        lv = nifty_tech["levels"]
        if is_tamil:
            return (
                f"NIFTY 50 முக்கிய நிலைகள் — Support 1: {lv['support_1']}, Support 2: {lv['support_2']}, "
                f"Pivot: {lv['pivot']}, Resistance 1: {lv['resistance_1']}, Resistance 2: {lv['resistance_2']}."
            )
        return (
            f"Key NIFTY 50 Levels — Support 1: {lv['support_1']}, Support 2: {lv['support_2']}, "
            f"Pivot: {lv['pivot']}, Resistance 1: {lv['resistance_1']}, Resistance 2: {lv['resistance_2']}."
        )

    if "risk" in q_lower or "wait" in q_lower or "fall" in q_lower or "ரிஸ்க்" in q_lower or "வெயிட்" in q_lower:
        if is_tamil:
            return (
                f"தற்போதைய அமைப்பு: {nifty['direction']} ({nifty['strength']}). "
                f"{nifty['invalidation']} "
                f"சிக்னல் NO_TRADE ஆக இருந்தால் அல்லது Risk-Reward 1.5-க்கு குறைவாக இருந்தால் பொறுமையாக காத்திருப்பதே சிறந்தது."
            )
        return (
            f"Current setup is {nifty['direction']} ({nifty['strength']}). {nifty['invalidation']} "
            f"If JARVIS shows NO_TRADE or conflicting VWAP/PCR readings, waiting for confirmation is the safer choice."
        )

    # Default NIFTY 50 Comprehensive Answer
    if is_tamil:
        return (
            f"NIFTY 50 தற்போது {nifty['current_price']} இல் உள்ளது. கணிப்பு: {nifty['direction']} ({nifty['strength']}). "
            f"Entry: {nifty['entry_price']} | T1: {nifty['target_1']} | T2: {nifty['target_2']} | SL: {nifty['stop_loss']} (R:R 1:{nifty['risk_reward']}). "
            f"PCR: {nifty_oc['pcr']}, Max Pain: {nifty_oc['max_pain']}. {nifty['reasons'][0]}"
        )
    return (
        f"NIFTY 50 is at {nifty['current_price']}. Outlook: {nifty['direction']} ({nifty['strength']}). "
        f"Conditional Entry: {nifty['entry_price']} | T1: {nifty['target_1']} | T2: {nifty['target_2']} | SL: {nifty['stop_loss']} (R:R 1:{nifty['risk_reward']}). "
        f"PCR is {nifty_oc['pcr']} with Max Pain at {nifty_oc['max_pain']}. {nifty['reasons'][0]}"
    )

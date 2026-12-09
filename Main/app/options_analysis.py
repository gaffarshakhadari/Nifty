import math
from datetime import datetime
import pytz
from scipy.stats import norm
from scipy.optimize import brentq
from app.config import get_settings

settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)
RISK_FREE_RATE = 0.068  # ~6.8% India 91-day T-bill yield


def _bs_price(S: float, K: float, T: float, r: float, sigma: float, option_type: str) -> float:
    if T <= 1e-6 or sigma <= 1e-6:
        return max(0.0, S - K) if option_type == "CE" else max(0.0, K - S)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if option_type == "CE":
        return S * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d2)
    return K * math.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)


def compute_iv_and_greeks(S: float, K: float, T: float, market_price: float, option_type: str) -> dict:
    """Computes Implied Volatility (via Brent's method) and Black-Scholes Greeks."""
    T = max(T, 1.0 / (365.0 * 24.0))  # floor at 1 hour to expiry
    intrinsic = max(0.0, S - K) if option_type == "CE" else max(0.0, K - S)

    iv = 0.16
    if market_price > intrinsic + 0.05:
        try:
            iv = brentq(
                lambda sig: _bs_price(S, K, T, RISK_FREE_RATE, sig, option_type) - market_price,
                0.03, 3.0, maxiter=50
            )
        except Exception:
            iv = 0.16

    d1 = (math.log(S / K) + (RISK_FREE_RATE + 0.5 * iv * iv) * T) / (iv * math.sqrt(T))
    d2 = d1 - iv * math.sqrt(T)
    pdf_d1 = norm.pdf(d1)

    if option_type == "CE":
        delta = norm.cdf(d1)
        theta = (-S * pdf_d1 * iv / (2 * math.sqrt(T)) - RISK_FREE_RATE * K * math.exp(-RISK_FREE_RATE * T) * norm.cdf(d2)) / 365.0
    else:
        delta = norm.cdf(d1) - 1.0
        theta = (-S * pdf_d1 * iv / (2 * math.sqrt(T)) + RISK_FREE_RATE * K * math.exp(-RISK_FREE_RATE * T) * norm.cdf(-d2)) / 365.0

    gamma = pdf_d1 / (S * iv * math.sqrt(T))
    vega = (S * pdf_d1 * math.sqrt(T)) / 100.0

    return {
        "iv": round(iv * 100, 2),
        "delta": round(delta, 3),
        "gamma": round(gamma, 5),
        "theta": round(theta, 2),
        "vega": round(vega, 2),
    }


def _classify_oi_buildup(oi_change: int, ltp: float) -> str:
    if oi_change > 25000:
        return "Fresh Writing / Buildup"
    elif oi_change < -25000:
        return "Short Covering / Unwinding"
    return "Neutral Activity"


def analyze_options_chain(raw_chain: dict) -> dict:
    spot = float(raw_chain["spot"])
    atm = float(raw_chain["atm"])
    expiry_str = raw_chain["expiry"]

    now_ist = datetime.now(IST)
    try:
        exp_dt = IST.localize(datetime.strptime(expiry_str + " 15:30:00", "%Y-%m-%d %H:%M:%S"))
        days_to_exp = max((exp_dt - now_ist).total_seconds() / 86400.0, 0.05)
    except Exception:
        days_to_exp = 3.0
    T = days_to_exp / 365.0

    rows = raw_chain.get("rows", [])
    total_ce_oi = 0
    total_pe_oi = 0
    total_ce_chg = 0
    total_pe_chg = 0
    enriched_rows = []

    for r in rows:
        k = float(r["strike"])
        ce = r.get("CE", {})
        pe = r.get("PE", {})

        ce_oi = int(ce.get("oi", 0))
        pe_oi = int(pe.get("oi", 0))
        ce_chg = int(ce.get("oi_change", 0))
        pe_chg = int(pe.get("oi_change", 0))

        total_ce_oi += ce_oi
        total_pe_oi += pe_oi
        total_ce_chg += ce_chg
        total_pe_chg += pe_chg

        ce_greeks = compute_iv_and_greeks(spot, k, T, float(ce.get("ltp", 0.0)), "CE")
        pe_greeks = compute_iv_and_greeks(spot, k, T, float(pe.get("ltp", 0.0)), "PE")

        ce_moneyness = "ATM" if k == atm else ("ITM" if k < spot else "OTM")
        pe_moneyness = "ATM" if k == atm else ("ITM" if k > spot else "OTM")

        enriched_rows.append({
            "strike": k,
            "is_atm": k == atm,
            "CE": {
                **ce,
                **ce_greeks,
                "moneyness": ce_moneyness,
                "oi_signal": _classify_oi_buildup(ce_chg, float(ce.get("ltp", 0))),
            },
            "PE": {
                **pe,
                **pe_greeks,
                "moneyness": pe_moneyness,
                "oi_signal": _classify_oi_buildup(pe_chg, float(pe.get("ltp", 0))),
            },
        })

    # Max Pain Calculation
    max_pain_strike = atm
    min_pain_value = float("inf")
    for candidate in enriched_rows:
        test_price = candidate["strike"]
        pain = 0.0
        for row in enriched_rows:
            k = row["strike"]
            pain += max(0.0, test_price - k) * row["CE"].get("oi", 0)
            pain += max(0.0, k - test_price) * row["PE"].get("oi", 0)
        if pain < min_pain_value:
            min_pain_value = pain
            max_pain_strike = test_price

    pcr = round(total_pe_oi / max(total_ce_oi, 1), 2)

    # Strongest Resistance (Highest CE OI) & Support (Highest PE OI)
    highest_ce = max(enriched_rows, key=lambda x: x["CE"].get("oi", 0)) if enriched_rows else {"strike": atm}
    highest_pe = max(enriched_rows, key=lambda x: x["PE"].get("oi", 0)) if enriched_rows else {"strike": atm}

    if pcr >= 1.25:
        options_bias = "BULLISH (Strong Put Writing Support)"
    elif pcr <= 0.75:
        options_bias = "BEARISH (Heavy Call Writing Resistance)"
    else:
        options_bias = "NEUTRAL / RANGE-BOUND"

    atm_row = next((r for r in enriched_rows if r["is_atm"]), enriched_rows[len(enriched_rows) // 2] if enriched_rows else None)
    atm_iv = round(((atm_row["CE"]["iv"] + atm_row["PE"]["iv"]) / 2.0), 2) if atm_row else 15.0

    return {
        "index": raw_chain["index"],
        "spot": spot,
        "atm_strike": atm,
        "expiry": expiry_str,
        "days_to_expiry": round(days_to_exp, 2),
        "source": raw_chain["source"],
        "pcr": pcr,
        "total_ce_oi": total_ce_oi,
        "total_pe_oi": total_pe_oi,
        "net_ce_oi_change": total_ce_chg,
        "net_pe_oi_change": total_pe_chg,
        "max_pain": max_pain_strike,
        "oi_resistance": highest_ce["strike"],
        "oi_support": highest_pe["strike"],
        "atm_iv": atm_iv,
        "options_bias": options_bias,
        "rows": enriched_rows,
    }

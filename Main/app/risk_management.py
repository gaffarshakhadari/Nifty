from app.config import get_settings

settings = get_settings()


def calculate_position_size(capital: float, entry: float, stop_loss: float, lot_size: int = 1) -> dict:
    risk_pct = settings.MAX_RISK_PER_TRADE_PCT
    max_risk_rupees = capital * (risk_pct / 100.0)
    per_unit_risk = max(abs(entry - stop_loss), 1.0)
    raw_qty = int(max_risk_rupees // per_unit_risk)
    lots = max(1, raw_qty // max(lot_size, 1))
    quantity = lots * max(lot_size, 1)
    actual_risk = round(quantity * per_unit_risk, 2)

    return {
        "capital": round(capital, 2),
        "risk_pct": risk_pct,
        "max_risk_allowed": round(max_risk_rupees, 2),
        "recommended_lots": lots,
        "recommended_qty": quantity,
        "actual_risk_rupees": actual_risk,
    }


def estimate_zerodha_charges(turnover: float, is_options: bool = True) -> float:
    """Realistic Zerodha brokerage + STT + exchange + GST + slippage estimate."""
    brokerage = 40.0  # Rs 20 buy + Rs 20 sell
    stt = turnover * (0.000625 if is_options else 0.00025)
    exch = turnover * (0.000355 if is_options else 0.00003)
    gst = 0.18 * (brokerage + exch)
    slippage = turnover * 0.0002
    return round(brokerage + stt + exch + gst + slippage, 2)

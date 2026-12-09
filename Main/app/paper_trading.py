from datetime import datetime
import pandas as pd
import numpy as np
from app.database import SessionLocal, PaperTrade, get_kv, set_kv
from app.risk_management import estimate_zerodha_charges
from app.config import get_settings

settings = get_settings()


def open_paper_trade(symbol: str, side: str, quantity: int, entry_price: float, stop_loss: float, target_price: float, notes: str = "") -> dict:
    db = SessionLocal()
    try:
        trade = PaperTrade(
            symbol=symbol,
            side=side.upper(),
            quantity=quantity,
            entry_price=round(entry_price, 2),
            stop_loss=round(stop_loss, 2),
            target_price=round(target_price, 2),
            status="OPEN",
            notes=notes,
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        return {"id": trade.id, "status": "OPEN", "symbol": trade.symbol, "entry": trade.entry_price}
    finally:
        db.close()


def close_paper_trade(trade_id: int, exit_price: float, status: str = "CLOSED_MANUAL") -> dict:
    db = SessionLocal()
    try:
        trade = db.query(PaperTrade).filter_by(id=trade_id, status="OPEN").first()
        if not trade:
            return {"error": "Open trade not found"}

        exit_price = round(exit_price, 2)
        if trade.side == "BUY":
            gross = (exit_price - trade.entry_price) * trade.quantity
        else:
            gross = (trade.entry_price - exit_price) * trade.quantity

        turnover = (trade.entry_price + exit_price) * trade.quantity
        charges = estimate_zerodha_charges(turnover, is_options=True)
        net = round(gross - charges, 2)

        trade.exit_price = exit_price
        trade.closed_at = datetime.utcnow()
        trade.status = status
        trade.gross_pnl = round(gross, 2)
        trade.charges = charges
        trade.net_pnl = net

        curr_cap = float(get_kv(db, "paper_capital", str(settings.INITIAL_CAPITAL)))
        set_kv(db, "paper_capital", str(round(curr_cap + net, 2)))
        db.commit()
        return {"id": trade.id, "status": status, "net_pnl": net}
    finally:
        db.close()


def update_open_positions_mtm(latest_prices: dict):
    """Checks SL and Target hits automatically on live/demo price ticks."""
    db = SessionLocal()
    try:
        open_trades = db.query(PaperTrade).filter_by(status="OPEN").all()
        for t in open_trades:
            ltp = latest_prices.get(t.symbol)
            if ltp is None:
                continue
            if t.side == "BUY":
                if ltp <= t.stop_loss:
                    close_paper_trade(t.id, t.stop_loss, "CLOSED_SL")
                elif ltp >= t.target_price:
                    close_paper_trade(t.id, t.target_price, "CLOSED_TP")
            else:
                if ltp >= t.stop_loss:
                    close_paper_trade(t.id, t.stop_loss, "CLOSED_SL")
                elif ltp <= t.target_price:
                    close_paper_trade(t.id, t.target_price, "CLOSED_TP")
    finally:
        db.close()


def get_paper_portfolio_summary(latest_prices: dict) -> dict:
    db = SessionLocal()
    try:
        cap = float(get_kv(db, "paper_capital", str(settings.INITIAL_CAPITAL)))
        all_trades = db.query(PaperTrade).order_by(PaperTrade.id.desc()).all()

        closed = [t for t in all_trades if t.status != "OPEN"]
        opened = [t for t in all_trades if t.status == "OPEN"]

        wins = [t for t in closed if t.net_pnl > 0]
        win_rate = round((len(wins) / len(closed)) * 100, 1) if closed else 0.0
        realized_pnl = round(sum(t.net_pnl for t in closed), 2)

        # Max drawdown calculation on equity curve
        eq = settings.INITIAL_CAPITAL
        peak = eq
        max_dd = 0.0
        for t in reversed(closed):
            eq += t.net_pnl
            peak = max(peak, eq)
            dd = ((peak - eq) / peak) * 100 if peak > 0 else 0.0
            max_dd = max(max_dd, dd)

        unrealized_pnl = 0.0
        open_list = []
        for t in opened:
            ltp = latest_prices.get(t.symbol, t.entry_price)
            upnl = ((ltp - t.entry_price) if t.side == "BUY" else (t.entry_price - ltp)) * t.quantity
            unrealized_pnl += upnl
            open_list.append({
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "qty": t.quantity,
                "entry": t.entry_price,
                "ltp": ltp,
                "sl": t.stop_loss,
                "target": t.target_price,
                "unrealized_pnl": round(upnl, 2),
            })

        history_list = [{
            "id": t.id,
            "symbol": t.symbol,
            "side": t.side,
            "qty": t.quantity,
            "entry": t.entry_price,
            "exit": t.exit_price,
            "status": t.status,
            "charges": t.charges,
            "net_pnl": t.net_pnl,
        } for t in closed[:25]]

        return {
            "initial_capital": settings.INITIAL_CAPITAL,
            "current_capital": round(cap, 2),
            "realized_pnl": realized_pnl,
            "unrealized_pnl": round(unrealized_pnl, 2),
            "total_trades": len(closed),
            "win_rate_pct": win_rate,
            "max_drawdown_pct": round(max_dd, 2),
            "open_positions": open_list,
            "trade_history": history_list,
        }
    finally:
        db.close()


def run_walk_forward_backtest(df: pd.DataFrame) -> dict:
    """
    Strictly causal walk-forward backtest (no look-ahead bias: decisions at bar i execute on bar i+1 open).
    """
    if len(df) < 40:
        return {"trades": 0, "win_rate": 0.0, "net_return_pct": 0.0}

    close = df["close"]
    ema9 = close.ewm(span=9, adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()

    trades = []
    position = 0
    entry_px = 0.0

    for i in range(25, len(df) - 1):
        # Signal observed strictly at close of bar i; executed at open of bar i+1
        if position == 0 and ema9.iloc[i] > ema21.iloc[i] and ema9.iloc[i - 1] <= ema21.iloc[i - 1]:
            position = 1
            entry_px = float(df["open"].iloc[i + 1])
        elif position == 1 and ema9.iloc[i] < ema21.iloc[i]:
            exit_px = float(df["open"].iloc[i + 1])
            ret = ((exit_px - entry_px) / entry_px) * 100 - 0.05  # 0.05% cost/slippage buffer
            trades.append(ret)
            position = 0

    wins = sum(1 for r in trades if r > 0)
    return {
        "strategy": "Causal EMA 9/21 Crossover (Next-Bar Open Execution)",
        "bars_tested": len(df),
        "trades": len(trades),
        "win_rate_pct": round((wins / len(trades)) * 100, 1) if trades else 0.0,
        "net_return_pct": round(float(np.sum(trades)), 2) if trades else 0.0,
        "safeguards": "Zero look-ahead bias (t+1 open fill) + 5 bps cost/slippage deduction.",
    }

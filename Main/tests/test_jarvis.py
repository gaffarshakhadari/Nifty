from fastapi.testclient import TestClient
from main import app
from app.market_data import _generate_realistic_ohlcv, fetch_raw_option_chain
from app.technical_analysis import analyze_technicals
from app.options_analysis import analyze_options_chain
from app.ai_engine import generate_market_signal
from app.news_sentiment import fetch_market_news_and_macro
from app.paper_trading import run_walk_forward_backtest

client = TestClient(app)


def test_health_endpoint():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "healthy"


def test_technical_and_options_pipeline():
    df = _generate_realistic_ohlcv("NIFTY 50", "5minute", 100)
    tech = analyze_technicals(df, "NIFTY 50", "5minute")
    assert "rsi_14" in tech["indicators"]
    assert "supertrend" in tech["indicators"]

    raw_oc = fetch_raw_option_chain("NIFTY 50")
    oc = analyze_options_chain(raw_oc)
    assert oc["pcr"] > 0
    assert oc["max_pain"] > 0

    sig = generate_market_signal(tech, oc, {"overall_sentiment": "NEUTRAL"}, vix_ltp=14.0)
    assert sig["direction"] in ("BULLISH", "BEARISH", "NO_TRADE")


def test_walk_forward_backtest():
    df = _generate_realistic_ohlcv("BANK NIFTY", "15minute", 120)
    bt = run_walk_forward_backtest(df)
    assert "win_rate_pct" in bt

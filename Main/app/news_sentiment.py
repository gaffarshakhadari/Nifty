import time
from datetime import datetime
import feedparser
import pytz
from app.config import get_settings

settings = get_settings()
IST = pytz.timezone(settings.TIMEZONE)

_NEWS_CACHE = {"ts": 0.0, "data": None}

BULLISH_WORDS = {"rally", "surge", "gain", "bull", "growth", "inflow", "cut", "high", "upgrade", "strong"}
BEARISH_WORDS = {"fall", "drop", "crash", "bear", "outflow", "inflation", "hike", "slump", "weak", "war", "tariff"}


def fetch_market_news_and_macro() -> dict:
    """Fetches public RSS market headlines and clearly labels macro indicators that require paid feeds."""
    if _NEWS_CACHE["data"] is not None and (time.time() - _NEWS_CACHE["ts"]) < 600:
        return _NEWS_CACHE["data"]

    now_str = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    feeds = [
        ("Economic Times Markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
        ("Moneycontrol Business", "https://www.moneycontrol.com/rss/MCtopnews.xml"),
    ]

    headlines = []
    sentiment_score = 0

    for source_name, url in feeds:
        try:
            parsed = feedparser.parse(url)
            for entry in parsed.entries[:4]:
                title = entry.get("title", "").strip()
                published = entry.get("published", now_str)
                words = set(title.lower().replace(",", "").replace(".", "").split())
                b_hits = len(words & BULLISH_WORDS)
                s_hits = len(words & BEARISH_WORDS)
                tag = "NEUTRAL"
                if b_hits > s_hits:
                    tag = "BULLISH"
                    sentiment_score += 1
                elif s_hits > b_hits:
                    tag = "BEARISH"
                    sentiment_score -= 1

                headlines.append({
                    "source": source_name,
                    "title": title,
                    "published": published,
                    "sentiment": tag,
                })
        except Exception:
            continue

    if not headlines:
        headlines = [{
            "source": "JARVIS Offline Fallback",
            "title": "External RSS feed temporarily unreachable; technical & options engine operating normally.",
            "published": now_str,
            "sentiment": "NEUTRAL",
        }]

    overall = "BULLISH" if sentiment_score > 1 else ("BEARISH" if sentiment_score < -1 else "NEUTRAL")

    # Never fabricate unavailable real-time GIFT NIFTY / FII-DII / Crude feeds without dedicated APIs
    macro_indicators = [
        {"name": "GIFT NIFTY", "status": "UNAVAILABLE (Requires NSE IX / paid global data feed)"},
        {"name": "US Markets (S&P 500 / NASDAQ)", "status": "DELAYED / CHECK HEADLINES"},
        {"name": "FII / DII Cash Activity", "status": "PUBLISHED POST-MARKET BY NSE (~6:30 PM IST)"},
        {"name": "USD/INR & Brent Crude", "status": "UNAVAILABLE (No paid FX/Commodity feed configured)"},
        {"name": "RBI Policy & Macro Events", "status": "MONITORED VIA LIVE NEWS FEEDS"},
    ]

    result = {
        "updated_at": now_str,
        "freshness": "LIVE RSS (10-min cache)",
        "overall_sentiment": overall,
        "sentiment_score": sentiment_score,
        "headlines": headlines[:8],
        "macro_indicators": macro_indicators,
    }
    _NEWS_CACHE["ts"] = time.time()
    _NEWS_CACHE["data"] = result
    return result

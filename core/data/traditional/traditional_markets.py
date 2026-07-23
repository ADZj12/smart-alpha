"""
smart-alpha/core/data/traditional/traditional_markets.py
Traditional markets — Alpha Vantage, Twelve Data, Yahoo Finance
Stocks, forex, commodities, macro indicators
"""

import requests
import logging
import os
from pathlib import Path
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR, ALPHA_VANTAGE_KEY
from core.database.db import get_connection

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "traditional_markets.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TIMEOUT = 10
HEADERS = {"User-Agent": "SmartAlpha/1.0"}
TWELVE_DATA_KEY = os.getenv("TWELVE_DATA_API_KEY", "")


def _get(url: str, params: dict = None, headers: dict = None) -> dict | None:
    try:
        r = requests.get(url, params=params,
                         headers=headers or HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"GET {url}: {e}")
        return None


# ══════════════════════════════════════════════════════════
# ALPHA VANTAGE — Stocks, Forex, Crypto, Indicators
# Free: 25 requests/day | Premium: $50/month unlimited
# Get key: https://www.alphavantage.co/support/#api-key
# ══════════════════════════════════════════════════════════
AV_BASE = "https://www.alphavantage.co/query"

def av_get_stock_price(symbol: str) -> dict | None:
    """Get real-time stock quote."""
    return _get(AV_BASE, {
        "function": "GLOBAL_QUOTE",
        "symbol": symbol.upper(),
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_forex(from_currency: str, to_currency: str) -> dict | None:
    """Get forex exchange rate."""
    return _get(AV_BASE, {
        "function": "CURRENCY_EXCHANGE_RATE",
        "from_currency": from_currency.upper(),
        "to_currency": to_currency.upper(),
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_daily(symbol: str, outputsize: str = "compact") -> dict | None:
    """Daily OHLCV data. outputsize: compact (100 days) or full (20 years)"""
    return _get(AV_BASE, {
        "function": "TIME_SERIES_DAILY",
        "symbol": symbol.upper(),
        "outputsize": outputsize,
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_intraday(symbol: str, interval: str = "5min") -> dict | None:
    """Intraday OHLCV. interval: 1min, 5min, 15min, 30min, 60min"""
    return _get(AV_BASE, {
        "function": "TIME_SERIES_INTRADAY",
        "symbol": symbol.upper(),
        "interval": interval,
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_rsi(symbol: str, interval: str = "daily",
               time_period: int = 14) -> dict | None:
    """RSI technical indicator."""
    return _get(AV_BASE, {
        "function": "RSI",
        "symbol": symbol.upper(),
        "interval": interval,
        "time_period": time_period,
        "series_type": "close",
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_macd(symbol: str, interval: str = "daily") -> dict | None:
    """MACD technical indicator."""
    return _get(AV_BASE, {
        "function": "MACD",
        "symbol": symbol.upper(),
        "interval": interval,
        "series_type": "close",
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_news_sentiment(tickers: str = None,
                           topics: str = None,
                           limit: int = 50) -> dict | None:
    """
    News + sentiment for stocks/crypto.
    tickers: comma-separated (e.g. "AAPL,BTC")
    topics: e.g. "earnings,ipo,cryptocurrency"
    """
    params = {
        "function": "NEWS_SENTIMENT",
        "limit": limit,
        "apikey": ALPHA_VANTAGE_KEY
    }
    if tickers:
        params["tickers"] = tickers
    if topics:
        params["topics"] = topics
    return _get(AV_BASE, params)

def av_get_top_movers() -> dict | None:
    """Get top gainers, losers, and most active stocks."""
    return _get(AV_BASE, {
        "function": "TOP_GAINERS_LOSERS",
        "apikey": ALPHA_VANTAGE_KEY
    })

def av_get_economic_indicator(function: str) -> dict | None:
    """
    Macro economic indicators.
    function options: REAL_GDP, INFLATION, UNEMPLOYMENT, FED_FUNDS_RATE,
                     RETAIL_SALES, CPI, NONFARM_PAYROLL
    """
    return _get(AV_BASE, {
        "function": function,
        "apikey": ALPHA_VANTAGE_KEY
    })


# ══════════════════════════════════════════════════════════
# TWELVE DATA — Better free tier than Alpha Vantage
# Free: 800 requests/day, 8 requests/minute
# Get key: https://twelvedata.com/
# ══════════════════════════════════════════════════════════
TD_BASE = "https://api.twelvedata.com"

def td_get_price(symbol: str) -> float | None:
    """Get real-time price."""
    data = _get(f"{TD_BASE}/price",
                {"symbol": symbol.upper(), "apikey": TWELVE_DATA_KEY})
    try:
        return float(data["price"])
    except (KeyError, TypeError):
        return None

def td_get_quote(symbol: str) -> dict | None:
    """Full quote with OHLCV, change, volume."""
    return _get(f"{TD_BASE}/quote",
                {"symbol": symbol.upper(), "apikey": TWELVE_DATA_KEY})

def td_get_time_series(symbol: str, interval: str = "1h",
                        outputsize: int = 100) -> dict | None:
    """Time series OHLCV. interval: 1min, 5min, 15min, 1h, 1day, 1week"""
    return _get(f"{TD_BASE}/time_series", {
        "symbol": symbol.upper(),
        "interval": interval,
        "outputsize": outputsize,
        "apikey": TWELVE_DATA_KEY
    })

def td_get_forex_pairs() -> list:
    """Get all available forex pairs."""
    data = _get(f"{TD_BASE}/forex_pairs", {"apikey": TWELVE_DATA_KEY})
    try:
        return data["data"]
    except (KeyError, TypeError):
        return []

def td_get_multiple_prices(symbols: list) -> dict:
    """Get prices for multiple symbols in one call."""
    sym_str = ",".join(s.upper() for s in symbols)
    data = _get(f"{TD_BASE}/price",
                {"symbol": sym_str, "apikey": TWELVE_DATA_KEY})
    if not data:
        return {}
    # Single symbol returns dict, multiple returns dict of dicts
    if isinstance(data, dict) and "price" in data:
        return {symbols[0]: float(data["price"])}
    return {sym: float(info["price"]) for sym, info in data.items()
            if "price" in info}

def td_get_technical_indicator(symbol: str, indicator: str,
                                interval: str = "1h") -> dict | None:
    """
    Technical indicators. indicator: rsi, macd, bbands, atr, ema, sma
    """
    return _get(f"{TD_BASE}/{indicator}", {
        "symbol": symbol.upper(),
        "interval": interval,
        "apikey": TWELVE_DATA_KEY
    })


# ══════════════════════════════════════════════════════════
# YAHOO FINANCE (Unofficial) — Free, no key, backup source
# ══════════════════════════════════════════════════════════
YF_BASE = "https://query1.finance.yahoo.com/v8/finance"

def yf_get_price(ticker: str) -> float | None:
    """Get Yahoo Finance price — no key needed."""
    data = _get(f"{YF_BASE}/chart/{ticker.upper()}",
                {"interval": "1d", "range": "1d"})
    try:
        return data["chart"]["result"][0]["meta"]["regularMarketPrice"]
    except (KeyError, IndexError, TypeError):
        return None

def yf_get_historical(ticker: str, period: str = "1mo",
                       interval: str = "1d") -> list:
    """Historical price data. period: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y"""
    data = _get(f"{YF_BASE}/chart/{ticker.upper()}",
                {"interval": interval, "range": period})
    try:
        result = data["chart"]["result"][0]
        timestamps = result["timestamp"]
        closes = result["indicators"]["quote"][0]["close"]
        return [
            {"timestamp": ts, "close": cl}
            for ts, cl in zip(timestamps, closes)
            if cl is not None
        ]
    except (KeyError, IndexError, TypeError):
        return []


# ══════════════════════════════════════════════════════════
# STORE + SYNC
# ══════════════════════════════════════════════════════════
WATCHLIST = {
    "stocks": ["AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "GOOGL", "META"],
    "forex": ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF"],
    "indices": ["SPY", "QQQ", "DIA", "VIX"],
    "commodities": ["GLD", "SLV", "USO"]
}

def sync_traditional_markets() -> dict:
    """Sync all traditional market data."""
    print("📈 Syncing traditional markets...")
    results = {}
    conn = get_connection()

    # Stocks via Twelve Data (better free tier)
    for symbol in WATCHLIST["stocks"][:5]:  # limit API calls
        price = td_get_price(symbol) if TWELVE_DATA_KEY else yf_get_price(symbol)
        if price:
            conn.execute("""
                INSERT INTO market_prices (symbol, asset_type, price, fetched_at)
                VALUES (?, 'stock', ?, CURRENT_TIMESTAMP)
            """, (symbol, price))
            results[symbol] = price

    # Forex
    for pair in WATCHLIST["forex"][:3]:
        price = td_get_price(pair) if TWELVE_DATA_KEY else None
        if price:
            conn.execute("""
                INSERT INTO market_prices (symbol, asset_type, price, fetched_at)
                VALUES (?, 'forex', ?, CURRENT_TIMESTAMP)
            """, (pair, price))

    conn.commit()
    conn.close()
    print(f"  ✅ Traditional markets: {len(results)} symbols synced")
    return results


if __name__ == "__main__":
    print("Testing traditional market APIs...")
    # Yahoo Finance (free, always works)
    aapl = yf_get_price("AAPL")
    print(f"AAPL (Yahoo Finance): ${aapl}")

    # Alpha Vantage
    if ALPHA_VANTAGE_KEY:
        forex = av_get_forex("EUR", "USD")
        print(f"EUR/USD (Alpha Vantage): {forex}")
    else:
        print("⚠️  Set ALPHA_VANTAGE_API_KEY in .env")

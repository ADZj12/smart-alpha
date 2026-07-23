"""
smart-alpha/core/data/crypto/exchanges.py
Crypto exchange APIs — Binance, Bybit, OKX, Kraken
Used for: price data, arbitrage detection, funding rates, order books
All support free public data endpoints (no key needed for market data)
"""

import time
import hmac
import hashlib
import requests
import logging
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "crypto_exchanges.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TIMEOUT = 8

def _get(url: str, params: dict = None, headers: dict = None) -> dict | list | None:
    try:
        r = requests.get(url, params=params,
                         headers=headers or {}, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"GET {url}: {e}")
        return None


# ══════════════════════════════════════════════════════════
# BINANCE — Largest by volume, 0.01% fees, built-in arb bot
# Public data — no key needed
# ══════════════════════════════════════════════════════════
BINANCE_BASE = "https://api.binance.com/api/v3"
BINANCE_FUTURES = "https://fapi.binance.com/fapi/v1"

def binance_get_price(symbol: str) -> float | None:
    """Get current price for a symbol (e.g. BTCUSDT)."""
    data = _get(f"{BINANCE_BASE}/ticker/price", {"symbol": symbol.upper()})
    return float(data["price"]) if data else None

def binance_get_all_prices() -> dict:
    """Get all spot prices at once — great for arbitrage scanning."""
    data = _get(f"{BINANCE_BASE}/ticker/price")
    if not data or not isinstance(data, list):
        return {}
    return {item["symbol"]: float(item["price"]) for item in data}

def binance_get_orderbook(symbol: str, limit: int = 20) -> dict | None:
    """Get order book depth."""
    return _get(f"{BINANCE_BASE}/depth", {"symbol": symbol.upper(), "limit": limit})

def binance_get_klines(symbol: str, interval: str = "1h",
                       limit: int = 100) -> list:
    """Get OHLCV candles. intervals: 1m, 5m, 15m, 1h, 4h, 1d"""
    data = _get(f"{BINANCE_BASE}/klines", {
        "symbol": symbol.upper(), "interval": interval, "limit": limit
    })
    return data if isinstance(data, list) else []

def binance_get_funding_rates(symbol: str = None) -> list:
    """Get perpetual futures funding rates — key for funding rate arbitrage."""
    params = {}
    if symbol:
        params["symbol"] = symbol.upper()
    data = _get(f"{BINANCE_FUTURES}/fundingRate", params)
    return data if isinstance(data, list) else []

def binance_get_24h_stats(symbol: str = None) -> dict | list | None:
    """24h price change stats — good for spotting momentum."""
    params = {}
    if symbol:
        params["symbol"] = symbol.upper()
    return _get(f"{BINANCE_BASE}/ticker/24hr", params)

def binance_get_exchange_info() -> dict | None:
    """All trading pairs and their rules."""
    return _get(f"{BINANCE_BASE}/exchangeInfo")


# ══════════════════════════════════════════════════════════
# BYBIT — Strong for derivatives + funding rate arb
# Public data — no key needed
# ══════════════════════════════════════════════════════════
BYBIT_BASE = "https://api.bybit.com/v5"

def bybit_get_price(symbol: str) -> float | None:
    """Get current Bybit price."""
    data = _get(f"{BYBIT_BASE}/market/tickers",
                {"category": "spot", "symbol": symbol.upper()})
    try:
        return float(data["result"]["list"][0]["lastPrice"])
    except (KeyError, IndexError, TypeError):
        return None

def bybit_get_all_prices(category: str = "spot") -> dict:
    """Get all Bybit prices. category: spot, linear (futures), inverse"""
    data = _get(f"{BYBIT_BASE}/market/tickers", {"category": category})
    try:
        return {
            item["symbol"]: float(item["lastPrice"])
            for item in data["result"]["list"]
        }
    except (KeyError, TypeError):
        return {}

def bybit_get_funding_rate(symbol: str) -> dict | None:
    """Get current + predicted funding rate for a perpetual."""
    data = _get(f"{BYBIT_BASE}/market/tickers",
                {"category": "linear", "symbol": symbol.upper()})
    try:
        item = data["result"]["list"][0]
        return {
            "symbol": symbol,
            "funding_rate": float(item.get("fundingRate", 0)),
            "next_funding_time": item.get("nextFundingTime"),
            "predicted_rate": float(item.get("predictedFundingRate", 0))
        }
    except (KeyError, IndexError, TypeError):
        return None

def bybit_get_orderbook(symbol: str, limit: int = 25) -> dict | None:
    data = _get(f"{BYBIT_BASE}/market/orderbook",
                {"category": "spot", "symbol": symbol.upper(), "limit": limit})
    return data.get("result") if data else None

def bybit_get_klines(symbol: str, interval: str = "60",
                     limit: int = 100) -> list:
    """Get Bybit candles. interval in minutes: 1, 5, 15, 60, 240, D"""
    data = _get(f"{BYBIT_BASE}/market/kline", {
        "category": "spot", "symbol": symbol.upper(),
        "interval": interval, "limit": limit
    })
    try:
        return data["result"]["list"]
    except (KeyError, TypeError):
        return []


# ══════════════════════════════════════════════════════════
# OKX — Strong for derivatives arbitrage
# Public data — no key needed
# ══════════════════════════════════════════════════════════
OKX_BASE = "https://www.okx.com/api/v5"

def okx_get_price(inst_id: str) -> float | None:
    """Get OKX price. inst_id format: BTC-USDT"""
    data = _get(f"{OKX_BASE}/market/ticker", {"instId": inst_id.upper()})
    try:
        return float(data["data"][0]["last"])
    except (KeyError, IndexError, TypeError):
        return None

def okx_get_all_prices(inst_type: str = "SPOT") -> dict:
    """Get all OKX prices. inst_type: SPOT, FUTURES, SWAP"""
    data = _get(f"{OKX_BASE}/market/tickers", {"instType": inst_type})
    try:
        return {
            item["instId"]: float(item["last"])
            for item in data["data"]
        }
    except (KeyError, TypeError):
        return {}

def okx_get_funding_rate(inst_id: str) -> dict | None:
    """Funding rate for OKX perpetual swap."""
    data = _get(f"{OKX_BASE}/public/funding-rate", {"instId": inst_id.upper()})
    try:
        return data["data"][0]
    except (KeyError, IndexError, TypeError):
        return None

def okx_get_orderbook(inst_id: str, depth: int = 20) -> dict | None:
    data = _get(f"{OKX_BASE}/market/books",
                {"instId": inst_id.upper(), "sz": depth})
    try:
        return data["data"][0]
    except (KeyError, IndexError, TypeError):
        return None


# ══════════════════════════════════════════════════════════
# KRAKEN — Best for EUR/GBP pairs + fiat-crypto arb
# Public data — no key needed
# ══════════════════════════════════════════════════════════
KRAKEN_BASE = "https://api.kraken.com/0/public"

def kraken_get_price(pair: str) -> float | None:
    """Get Kraken price. pair format: XBTUSD, ETHUSD"""
    data = _get(f"{KRAKEN_BASE}/Ticker", {"pair": pair.upper()})
    try:
        result = data["result"]
        key = list(result.keys())[0]
        return float(result[key]["c"][0])  # 'c' = last trade closed price
    except (KeyError, IndexError, TypeError):
        return None

def kraken_get_all_prices() -> dict:
    """Get all Kraken asset pair prices."""
    data = _get(f"{KRAKEN_BASE}/Ticker")
    if not data or "result" not in data:
        return {}
    return {
        pair: float(info["c"][0])
        for pair, info in data["result"].items()
    }

def kraken_get_orderbook(pair: str, count: int = 20) -> dict | None:
    data = _get(f"{KRAKEN_BASE}/Depth", {"pair": pair.upper(), "count": count})
    try:
        result = data["result"]
        key = list(result.keys())[0]
        return result[key]
    except (KeyError, IndexError, TypeError):
        return None

def kraken_get_ohlc(pair: str, interval: int = 60) -> list:
    """OHLC data. interval in minutes: 1, 5, 15, 30, 60, 240, 1440"""
    data = _get(f"{KRAKEN_BASE}/OHLC",
                {"pair": pair.upper(), "interval": interval})
    try:
        result = data["result"]
        key = [k for k in result.keys() if k != "last"][0]
        return result[key]
    except (KeyError, IndexError, TypeError):
        return []


# ══════════════════════════════════════════════════════════
# MULTI-EXCHANGE: Store prices to DB
# ══════════════════════════════════════════════════════════
def store_crypto_prices(exchange: str, prices: dict):
    """Store crypto prices from any exchange."""
    if not prices:
        return
    conn = get_connection()
    for symbol, price in prices.items():
        try:
            conn.execute("""
                INSERT INTO crypto_prices (symbol, price_usd, fetched_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
            """, (f"{exchange}:{symbol}", price))
        except Exception:
            pass
    conn.commit()
    conn.close()


def sync_all_crypto_prices(symbols: list = None) -> dict:
    """
    Fetch prices from all exchanges simultaneously.
    Returns dict of {exchange: {symbol: price}}
    """
    if symbols is None:
        symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]

    print("🔄 Syncing crypto prices from all exchanges...")
    all_prices = {}

    # Binance
    bnb = binance_get_all_prices()
    all_prices["binance"] = {s: bnb[s] for s in symbols if s in bnb}
    print(f"  ✅ Binance: {len(all_prices['binance'])} pairs")

    # Bybit
    byb = bybit_get_all_prices()
    all_prices["bybit"] = {s: byb[s] for s in symbols if s in byb}
    print(f"  ✅ Bybit: {len(all_prices['bybit'])} pairs")

    # OKX (different format: BTC-USDT)
    okx_symbols = [s.replace("USDT", "-USDT") for s in symbols]
    okx = okx_get_all_prices()
    all_prices["okx"] = {
        s.replace("-", ""): okx[s]
        for s in okx_symbols if s in okx
    }
    print(f"  ✅ OKX: {len(all_prices['okx'])} pairs")

    # Kraken (different format: XBTUSD)
    kraken_map = {"BTCUSDT": "XBTUSD", "ETHUSDT": "ETHUSD"}
    kr = {}
    for sym, k_sym in kraken_map.items():
        p = kraken_get_price(k_sym)
        if p:
            kr[sym] = p
    all_prices["kraken"] = kr
    print(f"  ✅ Kraken: {len(all_prices['kraken'])} pairs")

    # Store to DB
    for exchange, prices in all_prices.items():
        store_crypto_prices(exchange, prices)

    return all_prices


if __name__ == "__main__":
    print("Testing crypto exchange APIs...")
    btc_binance = binance_get_price("BTCUSDT")
    btc_bybit = bybit_get_price("BTCUSDT")
    btc_kraken = kraken_get_price("XBTUSD")
    print(f"BTC price — Binance: ${btc_binance:,.2f}")
    print(f"BTC price — Bybit:   ${btc_bybit:,.2f}")
    print(f"BTC price — Kraken:  ${btc_kraken:,.2f}")
    if btc_binance and btc_bybit:
        gap = abs(btc_binance - btc_bybit)
        print(f"Spread: ${gap:.2f} ({gap/btc_binance*100:.4f}%)")

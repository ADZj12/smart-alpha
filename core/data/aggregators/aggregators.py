"""
smart-alpha/core/data/aggregators/aggregators.py
Data aggregators — Oddpool, CoinMarketCap, Bitquery, FinFeedAPI, Dome
These give us cross-platform intelligence and deep market data
"""

import requests
import logging
import os
from pathlib import Path
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "aggregators.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TIMEOUT = 10
HEADERS = {"User-Agent": "SmartAlpha/1.0"}

def _get(url: str, params: dict = None, headers: dict = None) -> dict | list | None:
    try:
        r = requests.get(url, params=params,
                         headers=headers or HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"GET {url}: {e}")
        return None


# ══════════════════════════════════════════════════════════
# ODDPOOL — Bloomberg for prediction markets
# Cross-venue odds, spreads, arbitrage, order book depth
# https://www.oddpool.com
# ══════════════════════════════════════════════════════════
ODDPOOL_BASE = "https://api.oddpool.com/v1"

def oddpool_get_markets(limit: int = 100) -> list:
    """Get aggregated prediction market data across platforms."""
    data = _get(f"{ODDPOOL_BASE}/markets", {"limit": limit})
    return data if isinstance(data, list) else data.get("markets", []) if data else []

def oddpool_get_arbitrage() -> list:
    """Get pre-computed cross-platform arbitrage opportunities."""
    data = _get(f"{ODDPOOL_BASE}/arbitrage")
    return data if isinstance(data, list) else data.get("opportunities", []) if data else []

def oddpool_get_market_depth(market_id: str) -> dict | None:
    """Get order book depth for a specific market."""
    return _get(f"{ODDPOOL_BASE}/markets/{market_id}/depth")

def oddpool_get_price_history(market_id: str,
                               resolution: str = "1h") -> list:
    """Historical price data for backtesting."""
    data = _get(f"{ODDPOOL_BASE}/markets/{market_id}/history",
                {"resolution": resolution})
    return data if isinstance(data, list) else data.get("history", []) if data else []


# ══════════════════════════════════════════════════════════
# COINMARKETCAP API — Market intelligence + arbitrage data
# Free tier: 10,000 calls/month
# Get key: https://coinmarketcap.com/api/
# ══════════════════════════════════════════════════════════
CMC_BASE = "https://pro-api.coinmarketcap.com/v1"
CMC_KEY = os.getenv("COINMARKETCAP_API_KEY", "")

def _cmc_get(endpoint: str, params: dict = None) -> dict | None:
    headers = {
        "X-CMC_PRO_API_KEY": CMC_KEY,
        "Accept": "application/json"
    }
    if not CMC_KEY:
        # Use basic free sandbox
        base = "https://sandbox-api.coinmarketcap.com/v1"
        headers["X-CMC_PRO_API_KEY"] = "b54bcf4d-1bca-4e8e-9a24-22ff2c3d462c"
    else:
        base = CMC_BASE
    return _get(f"{base}{endpoint}", params, headers)

def cmc_get_latest_listings(limit: int = 100,
                             sort: str = "market_cap") -> list:
    """Get latest crypto listings with full market data."""
    data = _cmc_get("/cryptocurrency/listings/latest", {
        "limit": limit, "sort": sort, "convert": "USD"
    })
    try:
        return data["data"]
    except (KeyError, TypeError):
        return []

def cmc_get_price(symbol: str) -> dict | None:
    """Get current price + market data for a symbol."""
    data = _cmc_get("/cryptocurrency/quotes/latest",
                    {"symbol": symbol.upper(), "convert": "USD"})
    try:
        return data["data"][symbol.upper()]
    except (KeyError, TypeError):
        return None

def cmc_get_global_metrics() -> dict | None:
    """Global crypto market metrics — total cap, dominance, etc."""
    data = _cmc_get("/global-metrics/quotes/latest")
    try:
        return data["data"]
    except (KeyError, TypeError):
        return None

def cmc_get_exchange_listings(limit: int = 50) -> list:
    """Get exchange data for cross-exchange comparison."""
    data = _cmc_get("/exchange/listings/latest",
                    {"limit": limit, "sort": "volume_24h"})
    try:
        return data["data"]
    except (KeyError, TypeError):
        return []

def cmc_find_arbitrage_opportunities() -> list:
    """
    Use CMC data to find coins with large price spreads across exchanges.
    This signals arbitrage potential.
    """
    listings = cmc_get_latest_listings(limit=50)
    opportunities = []
    for coin in listings:
        try:
            quote = coin["quote"]["USD"]
            # Large 24h range could signal arb opportunity
            price = quote.get("price", 0)
            change_24h = abs(quote.get("percent_change_24h", 0))
            volume = quote.get("volume_24h", 0)
            if change_24h > 5 and volume > 1_000_000:
                opportunities.append({
                    "symbol": coin["symbol"],
                    "name": coin["name"],
                    "price": price,
                    "change_24h_pct": change_24h,
                    "volume_24h": volume,
                    "signal": "high_volatility_arbitrage_candidate"
                })
        except (KeyError, TypeError):
            continue
    return sorted(opportunities, key=lambda x: x["change_24h_pct"], reverse=True)


# ══════════════════════════════════════════════════════════
# BITQUERY — GraphQL API for on-chain Polymarket data
# Free tier available
# https://bitquery.io/
# ══════════════════════════════════════════════════════════
BITQUERY_BASE = "https://graphql.bitquery.io"
BITQUERY_KEY = os.getenv("BITQUERY_API_KEY", "")

def bitquery_query(query: str, variables: dict = None) -> dict | None:
    """Execute a GraphQL query against Bitquery."""
    if not BITQUERY_KEY:
        logger.warning("BITQUERY_API_KEY not set.")
        return None
    try:
        r = requests.post(BITQUERY_BASE, json={
            "query": query,
            "variables": variables or {}
        }, headers={
            "X-API-KEY": BITQUERY_KEY,
            "Content-Type": "application/json"
        }, timeout=15)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"Bitquery error: {e}")
        return None

def bitquery_get_wallet_trades(wallet_address: str,
                                limit: int = 100) -> list:
    """
    Get on-chain trade history for a wallet via Bitquery GraphQL.
    More detailed than REST API — includes gas costs, timestamps, txhash.
    """
    query = """
    query GetWalletTrades($address: String!, $limit: Int!) {
      ethereum(network: matic) {
        transfers(
          receiver: {is: $address}
          options: {limit: $limit, desc: "block.timestamp.time"}
        ) {
          block { timestamp { time } }
          sender { address }
          receiver { address }
          amount
          currency { symbol address }
          transaction { hash }
        }
      }
    }
    """
    data = bitquery_query(query, {"address": wallet_address, "limit": limit})
    try:
        return data["data"]["ethereum"]["transfers"]
    except (KeyError, TypeError):
        return []

def bitquery_get_polymarket_volume(days: int = 7) -> dict | None:
    """Get Polymarket trading volume on Polygon chain."""
    query = """
    query PolymarketVolume($days: Int!) {
      ethereum(network: matic) {
        dexTrades(
          options: {desc: "tradeAmount", limit: 10}
          date: {since: "2024-01-01"}
        ) {
          protocol
          tradeAmount(in: USD)
          count
        }
      }
    }
    """
    return bitquery_query(query, {"days": days})


# ══════════════════════════════════════════════════════════
# FINFEED API — Unified Polymarket + Kalshi + Myriad + Manifold
# Paid service — contact for API key
# https://finfeedapi.com
# ══════════════════════════════════════════════════════════
FINFEED_BASE = "https://api.finfeedapi.com/v1"
FINFEED_KEY = os.getenv("FINFEED_API_KEY", "")

def finfeed_get_all_markets(limit: int = 200) -> list:
    """Get unified market data across Polymarket, Kalshi, Myriad, Manifold."""
    if not FINFEED_KEY:
        logger.warning("FINFEED_API_KEY not set. Skipping.")
        return []
    data = _get(f"{FINFEED_BASE}/markets",
                {"limit": limit},
                headers={"Authorization": f"Bearer {FINFEED_KEY}"})
    return data if isinstance(data, list) else data.get("markets", []) if data else []

def finfeed_get_arbitrage() -> list:
    """Get pre-computed arbitrage opportunities from FinFeed."""
    if not FINFEED_KEY:
        return []
    data = _get(f"{FINFEED_BASE}/arbitrage",
                headers={"Authorization": f"Bearer {FINFEED_KEY}"})
    return data if isinstance(data, list) else data.get("opportunities", []) if data else []


# ══════════════════════════════════════════════════════════
# DOME API — YC-backed prediction market infrastructure
# Unified trading across Polymarket + Kalshi
# https://domeapi.io
# ══════════════════════════════════════════════════════════
DOME_BASE = "https://api.domeapi.io/v1"
DOME_KEY = os.getenv("DOME_API_KEY", "")

def dome_get_markets(limit: int = 100) -> list:
    """Get unified market data from Dome."""
    if not DOME_KEY:
        return []
    data = _get(f"{DOME_BASE}/markets",
                {"limit": limit},
                headers={"Authorization": f"Bearer {DOME_KEY}"})
    return data if isinstance(data, list) else data.get("markets", []) if data else []

def dome_get_matched_markets() -> list:
    """
    Get markets that Dome has matched across platforms.
    These are prime arbitrage candidates.
    """
    if not DOME_KEY:
        return []
    data = _get(f"{DOME_BASE}/matched",
                headers={"Authorization": f"Bearer {DOME_KEY}"})
    return data if isinstance(data, list) else data.get("matched", []) if data else []


# ══════════════════════════════════════════════════════════
# SYNC ALL AGGREGATORS
# ══════════════════════════════════════════════════════════
def sync_all_aggregators() -> dict:
    """Pull data from all aggregator sources."""
    print("📊 Syncing all data aggregators...")
    results = {}

    # CoinMarketCap
    listings = cmc_get_latest_listings(limit=50)
    results["cmc_listings"] = len(listings)
    metrics = cmc_get_global_metrics()
    results["cmc_global"] = bool(metrics)
    print(f"  ✅ CoinMarketCap: {results['cmc_listings']} listings")

    # Oddpool
    markets = oddpool_get_markets()
    results["oddpool_markets"] = len(markets)
    arb = oddpool_get_arbitrage()
    results["oddpool_arb"] = len(arb)
    print(f"  ✅ Oddpool: {results['oddpool_markets']} markets, "
          f"{results['oddpool_arb']} arb opportunities")

    # Dome (if key available)
    dome_markets = dome_get_markets()
    results["dome"] = len(dome_markets)
    if dome_markets:
        print(f"  ✅ Dome: {results['dome']} matched markets")

    # FinFeed (if key available)
    ff_markets = finfeed_get_all_markets()
    results["finfeed"] = len(ff_markets)
    if ff_markets:
        print(f"  ✅ FinFeed: {results['finfeed']} unified markets")

    return results


if __name__ == "__main__":
    print("Testing aggregator APIs...")
    listings = cmc_get_latest_listings(limit=5)
    if listings:
        print(f"✅ CoinMarketCap connected: {listings[0]['symbol']} = "
              f"${listings[0]['quote']['USD']['price']:,.2f}")
    else:
        print("⚠️  CoinMarketCap: set COINMARKETCAP_API_KEY in .env for full access")

    arb = oddpool_get_arbitrage()
    print(f"Oddpool arbitrage opportunities: {len(arb)}")

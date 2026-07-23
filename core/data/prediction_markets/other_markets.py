"""
smart-alpha/core/data/prediction_markets/other_markets.py
Limitless, Opinion, Manifold — additional prediction market APIs
All free, no key required for data
"""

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
    filename=LOGS_DIR / "other_markets.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

HEADERS = {"User-Agent": "SmartAlpha/1.0", "Content-Type": "application/json"}


def _get(url: str, params: dict = None, headers: dict = None) -> dict | list | None:
    try:
        r = requests.get(url, params=params,
                         headers=headers or HEADERS, timeout=10)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"GET {url} failed: {e}")
        return None


# ══════════════════════════════════════════════════════════
# LIMITLESS — Base chain, fast-settling, $1B+ traded
# Docs: https://docs.limitless.exchange/api
# ══════════════════════════════════════════════════════════
LIMITLESS_BASE = "https://api.limitless.exchange/v1"

def limitless_get_markets(limit: int = 50) -> list:
    """Fetch active Limitless markets."""
    data = _get(f"{LIMITLESS_BASE}/markets", {"limit": limit, "status": "active"})
    if not data:
        return []
    return data if isinstance(data, list) else data.get("markets", [])

def limitless_get_orderbook(market_id: str) -> dict | None:
    """Fetch Limitless order book for a market."""
    return _get(f"{LIMITLESS_BASE}/orderbook/{market_id}")

def limitless_get_trades(market_id: str, limit: int = 100) -> list:
    """Fetch recent trades for a Limitless market."""
    data = _get(f"{LIMITLESS_BASE}/trades", {"market": market_id, "limit": limit})
    if not data:
        return []
    return data if isinstance(data, list) else data.get("trades", [])


# ══════════════════════════════════════════════════════════
# OPINION — BNB Chain CLOB, AI oracle resolution
# Docs: https://docs.opinion.markets/api
# Python SDK: pip install opinion-clob-sdk
# ══════════════════════════════════════════════════════════
OPINION_BASE = "https://api.opinion.markets/v1"

def opinion_get_markets(limit: int = 50) -> list:
    """Fetch active Opinion markets."""
    data = _get(f"{OPINION_BASE}/markets", {"limit": limit, "status": "active"})
    if not data:
        return []
    return data if isinstance(data, list) else data.get("markets", [])

def opinion_get_orderbook(market_id: str) -> dict | None:
    return _get(f"{OPINION_BASE}/orderbook/{market_id}")

def opinion_get_candles(market_id: str, resolution: str = "1h") -> list:
    """Fetch OHLCV candles for a market — good for trend analysis."""
    data = _get(f"{OPINION_BASE}/candles/{market_id}", {"resolution": resolution})
    if not data:
        return []
    return data if isinstance(data, list) else data.get("candles", [])


# ══════════════════════════════════════════════════════════
# MANIFOLD — Free-to-play, great for pattern testing
# Docs: https://docs.manifold.markets/api
# ══════════════════════════════════════════════════════════
MANIFOLD_BASE = "https://api.manifold.markets/v0"

def manifold_get_markets(limit: int = 100, before: str = None) -> list:
    """Fetch Manifold markets — great for backtesting patterns."""
    params = {"limit": limit, "sort": "liquidity"}
    if before:
        params["before"] = before
    data = _get(f"{MANIFOLD_BASE}/markets", params)
    return data if isinstance(data, list) else []

def manifold_get_market(market_id: str) -> dict | None:
    return _get(f"{MANIFOLD_BASE}/market/{market_id}")

def manifold_get_bets(market_id: str, limit: int = 200) -> list:
    """Get all bets on a Manifold market — analyze winner patterns."""
    data = _get(f"{MANIFOLD_BASE}/bets", {"contractId": market_id, "limit": limit})
    return data if isinstance(data, list) else []

def manifold_get_user_bets(username: str, limit: int = 200) -> list:
    """Get bets for a specific Manifold user — track top performers."""
    data = _get(f"{MANIFOLD_BASE}/bets", {"username": username, "limit": limit})
    return data if isinstance(data, list) else []

def manifold_get_leaderboard() -> list:
    """Get top Manifold users by profit."""
    data = _get(f"{MANIFOLD_BASE}/leaderboard", {"kind": "profit"})
    return data if isinstance(data, list) else data.get("topTraders", []) if data else []


# ══════════════════════════════════════════════════════════
# UNIFIED: Store all external markets to DB
# ══════════════════════════════════════════════════════════
def store_external_markets(source: str, markets: list):
    """Generic storage for any prediction market."""
    if not markets:
        return 0
    conn = get_connection()
    stored = 0
    for m in markets:
        try:
            market_id = (m.get("id") or m.get("marketId") or
                         m.get("conditionId") or m.get("slug", ""))
            if not market_id:
                continue
            question = (m.get("question") or m.get("title") or
                        m.get("name") or "")
            yes_price = float(
                m.get("probability") or m.get("lastPrice") or
                m.get("yes_price") or 0
            )
            conn.execute("""
                INSERT INTO external_markets
                    (source, market_id, question, category, yes_price,
                     no_price, volume, end_date, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(source, market_id) DO UPDATE SET
                    yes_price=excluded.yes_price,
                    no_price=excluded.no_price,
                    volume=excluded.volume,
                    fetched_at=CURRENT_TIMESTAMP
            """, (
                source,
                str(market_id),
                question,
                m.get("category", ""),
                yes_price,
                round(1 - yes_price, 4),
                float(m.get("volume") or m.get("totalLiquidity") or 0),
                m.get("closeTime") or m.get("endDate") or ""
            ))
            stored += 1
        except Exception as e:
            logger.error(f"[{source}] Store error: {e}")
    conn.commit()
    conn.close()
    logger.info(f"[{source}] Stored {stored} markets.")
    return stored


def sync_all_prediction_markets():
    """Sync all prediction market sources."""
    print("🔄 Syncing all prediction markets...")
    results = {}

    # Limitless
    markets = limitless_get_markets(50)
    results["limitless"] = store_external_markets("limitless", markets)

    # Opinion
    markets = opinion_get_markets(50)
    results["opinion"] = store_external_markets("opinion", markets)

    # Manifold
    markets = manifold_get_markets(100)
    results["manifold"] = store_external_markets("manifold", markets)

    for source, count in results.items():
        print(f"  ✅ {source}: {count} markets stored")
    return results


if __name__ == "__main__":
    print("Testing prediction market APIs...")
    m = manifold_get_markets(limit=3)
    print(f"Manifold: {len(m)} markets fetched")
    if m:
        print(f"  Sample: {m[0].get('question', '')[:60]}")

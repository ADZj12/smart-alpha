"""
smart-alpha/core/data/polymarket.py
Polymarket data collector — markets, prices, wallet trades
"""

import time
import logging
import requests
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import POLYMARKET_CLOB_URL, POLYMARKET_GAMMA_URL, LOGS_DIR
from core.database.db import get_connection

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "polymarket.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

HEADERS = {"User-Agent": "SmartAlpha/1.0"}
REQUEST_DELAY = 0.5  # seconds between requests


def _get(url: str, params: dict = None) -> dict | list | None:
    """Safe GET request with error handling."""
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        logger.error(f"Request failed: {url} — {e}")
        return None


# ── Markets ─────────────────────────────────────────────────
def fetch_active_markets(limit: int = 100, offset: int = 0) -> list:
    """Fetch active prediction markets from Polymarket."""
    url = f"{POLYMARKET_GAMMA_URL}/markets"
    params = {"active": "true", "limit": limit, "offset": offset}
    data = _get(url, params)
    if not data:
        return []
    markets = data if isinstance(data, list) else data.get("markets", [])
    logger.info(f"Fetched {len(markets)} active markets.")
    return markets


def fetch_market_by_id(market_id: str) -> dict | None:
    """Fetch a single market by ID."""
    url = f"{POLYMARKET_GAMMA_URL}/markets/{market_id}"
    return _get(url)


def store_markets(markets: list):
    """Store/update markets in the database."""
    conn = get_connection()
    stored = 0
    for m in markets:
        try:
            market_id = m.get("id") or m.get("conditionId", "")
            if not market_id:
                continue
            tokens = m.get("tokens", [{}])
            yes_price = float(tokens[0].get("price", 0)) if tokens else 0
            no_price = float(tokens[1].get("price", 0)) if len(tokens) > 1 else 0
            conn.execute("""
                INSERT INTO polymarket_markets
                    (market_id, question, category, yes_price, no_price, volume, liquidity, end_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market_id) DO UPDATE SET
                    yes_price=excluded.yes_price,
                    no_price=excluded.no_price,
                    volume=excluded.volume,
                    liquidity=excluded.liquidity,
                    fetched_at=CURRENT_TIMESTAMP
            """, (
                market_id,
                m.get("question", ""),
                m.get("category", ""),
                yes_price,
                no_price,
                float(m.get("volume", 0) or 0),
                float(m.get("liquidity", 0) or 0),
                m.get("endDate", "")
            ))
            stored += 1
        except Exception as e:
            logger.error(f"Error storing market {m.get('id')}: {e}")
    conn.commit()
    conn.close()
    logger.info(f"Stored {stored} markets in database.")
    return stored


# ── Order Book ──────────────────────────────────────────────
def fetch_order_book(token_id: str) -> dict | None:
    """Fetch live order book for a market token."""
    url = f"{POLYMARKET_CLOB_URL}/book"
    params = {"token_id": token_id}
    return _get(url, params)


def calculate_volume_spike(current_volume: float, prev_volume: float) -> float:
    """Calculate volume spike ratio."""
    if prev_volume == 0:
        return 0.0
    return (current_volume - prev_volume) / prev_volume


# ── Wallet Activity ─────────────────────────────────────────
def fetch_wallet_trades(wallet_address: str, limit: int = 500) -> list:
    """Fetch trade history for a specific wallet."""
    url = f"{POLYMARKET_GAMMA_URL}/trades"
    params = {"maker": wallet_address, "limit": limit}
    data = _get(url, params)
    if not data:
        return []
    return data if isinstance(data, list) else data.get("trades", [])


def fetch_top_traders(limit: int = 100) -> list:
    """Fetch top performing traders by volume."""
    url = f"{POLYMARKET_GAMMA_URL}/leaderboard"
    params = {"limit": limit}
    data = _get(url, params)
    if not data:
        return []
    return data if isinstance(data, list) else data.get("data", [])


def fetch_market_trades(market_id: str, limit: int = 200) -> list:
    """Fetch recent trades for a specific market."""
    url = f"{POLYMARKET_GAMMA_URL}/trades"
    params = {"market": market_id, "limit": limit}
    data = _get(url, params)
    if not data:
        return []
    return data if isinstance(data, list) else data.get("trades", [])


# ── Full Sync ───────────────────────────────────────────────
def sync_markets():
    """Fetch and store all active markets."""
    print("🔄 Syncing Polymarket markets...")
    all_markets = []
    offset = 0
    limit = 100
    while True:
        batch = fetch_active_markets(limit=limit, offset=offset)
        if not batch:
            break
        all_markets.extend(batch)
        if len(batch) < limit:
            break
        offset += limit
        time.sleep(REQUEST_DELAY)
    stored = store_markets(all_markets)
    print(f"✅ Synced {stored} markets from Polymarket.")
    return stored


if __name__ == "__main__":
    print("Testing Polymarket connection...")
    markets = fetch_active_markets(limit=5)
    if markets:
        print(f"✅ Connected! First market: {markets[0].get('question', 'N/A')[:60]}")
    else:
        print("❌ Could not connect to Polymarket API.")

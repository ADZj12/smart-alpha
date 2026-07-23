"""
smart-alpha/core/data/prediction_markets/kalshi.py
Kalshi API — CFTC-regulated US prediction markets
Requires: KYC account + API key from kalshi.com
Docs: https://trading-api.kalshi.com/docs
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
    filename=LOGS_DIR / "kalshi.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

KALSHI_BASE = "https://trading-api.kalshi.com/trade-api/v2"
KALSHI_DEMO = "https://demo-api.kalshi.co/trade-api/v2"  # Use for testing


class KalshiClient:
    def __init__(self, api_key: str = None, demo: bool = False):
        self.base = KALSHI_DEMO if demo else KALSHI_BASE
        self.session = requests.Session()
        self.token = None
        if api_key:
            self.api_key = api_key

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _get(self, endpoint: str, params: dict = None) -> dict | None:
        try:
            r = self.session.get(
                f"{self.base}{endpoint}",
                params=params,
                headers=self._headers(),
                timeout=10
            )
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            logger.error(f"Kalshi GET {endpoint} failed: {e}")
            return None

    def login(self, email: str, password: str) -> bool:
        """Authenticate with Kalshi (email + password)."""
        try:
            r = self.session.post(
                f"{self.base}/login",
                json={"email": email, "password": password},
                headers={"Content-Type": "application/json"},
                timeout=10
            )
            data = r.json()
            self.token = data.get("token")
            if self.token:
                logger.info("Kalshi login successful.")
                return True
            return False
        except Exception as e:
            logger.error(f"Kalshi login failed: {e}")
            return False

    # ── Markets ───────────────────────────────────────────
    def get_markets(self, limit: int = 100, cursor: str = None,
                    status: str = "open") -> dict | None:
        """Fetch active Kalshi markets."""
        params = {"limit": limit, "status": status}
        if cursor:
            params["cursor"] = cursor
        return self._get("/markets", params)

    def get_market(self, ticker: str) -> dict | None:
        """Get a single Kalshi market by ticker."""
        return self._get(f"/markets/{ticker}")

    def get_market_orderbook(self, ticker: str, depth: int = 10) -> dict | None:
        """Get order book for a market."""
        return self._get(f"/markets/{ticker}/orderbook", {"depth": depth})

    def get_market_history(self, ticker: str, limit: int = 100) -> dict | None:
        """Get price history for a market."""
        return self._get(f"/markets/{ticker}/history", {"limit": limit})

    def get_trades(self, ticker: str = None, limit: int = 100) -> dict | None:
        """Get recent trades, optionally filtered by market."""
        params = {"limit": limit}
        if ticker:
            params["ticker"] = ticker
        return self._get("/trades", params)

    # ── Cross-Platform Arbitrage Detection ───────────────
    def find_arbitrage_vs_polymarket(self, kalshi_markets: list,
                                     poly_markets: list) -> list:
        """
        Compare Kalshi vs Polymarket prices on same events.
        Returns opportunities where price gap > 2%.
        """
        opportunities = []
        for km in kalshi_markets:
            for pm in poly_markets:
                # Match by similar question text
                km_q = km.get("title", "").lower()
                pm_q = pm.get("question", "").lower()
                # Simple keyword overlap check
                km_words = set(km_q.split())
                pm_words = set(pm_q.split())
                overlap = len(km_words & pm_words)
                if overlap >= 3:
                    # Check price gap
                    kalshi_yes = km.get("yes_bid", 0)
                    poly_yes = pm.get("yes_price", 0)
                    gap = abs(kalshi_yes - poly_yes)
                    if gap > 0.02:
                        opportunities.append({
                            "type": "cross_platform_arb",
                            "kalshi_ticker": km.get("ticker"),
                            "kalshi_question": km.get("title"),
                            "polymarket_id": pm.get("market_id"),
                            "kalshi_yes_price": kalshi_yes,
                            "poly_yes_price": poly_yes,
                            "gap_pct": round(gap * 100, 2),
                            "potential_profit_pct": round((gap - 0.01) * 100, 2),
                            "detected_at": datetime.utcnow().isoformat()
                        })
        return sorted(opportunities, key=lambda x: x["gap_pct"], reverse=True)

    # ── Store to DB ───────────────────────────────────────
    def store_markets(self, markets: list):
        """Store Kalshi markets in database."""
        if not markets:
            return 0
        conn = get_connection()
        stored = 0
        for m in markets:
            try:
                conn.execute("""
                    INSERT INTO external_markets
                        (source, market_id, question, category, yes_price,
                         no_price, volume, end_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source, market_id) DO UPDATE SET
                        yes_price=excluded.yes_price,
                        no_price=excluded.no_price,
                        volume=excluded.volume,
                        fetched_at=CURRENT_TIMESTAMP
                """, (
                    "kalshi",
                    m.get("ticker", ""),
                    m.get("title", ""),
                    m.get("category", ""),
                    float(m.get("yes_bid", 0) or 0),
                    float(m.get("no_bid", 0) or 0),
                    float(m.get("volume", 0) or 0),
                    m.get("close_time", "")
                ))
                stored += 1
            except Exception as e:
                logger.error(f"Store market error: {e}")
        conn.commit()
        conn.close()
        return stored


def get_kalshi_client(demo: bool = True) -> KalshiClient:
    """Factory — returns a Kalshi client (demo mode by default for safety)."""
    import os
    from dotenv import load_dotenv
    load_dotenv("config/.env")
    key = os.getenv("KALSHI_API_KEY", "")
    return KalshiClient(api_key=key, demo=demo)


if __name__ == "__main__":
    print("Testing Kalshi API (demo mode)...")
    client = get_kalshi_client(demo=True)
    data = client.get_markets(limit=5)
    if data:
        markets = data.get("markets", [])
        print(f"✅ Kalshi connected! Found {len(markets)} markets.")
        for m in markets[:3]:
            print(f"  {m.get('ticker')}: {m.get('title', '')[:60]}")
    else:
        print("⚠️  Kalshi API requires login. Set KALSHI_EMAIL + KALSHI_PASSWORD in .env")

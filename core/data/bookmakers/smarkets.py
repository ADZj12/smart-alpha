"""
smart-alpha/core/data/bookmakers/smarkets.py
Smarkets Exchange API — Official betting exchange (like Betfair)
Lower commission than Betfair (2% vs 5%)
Official API: https://developer.smarkets.com/
Supports: back/lay bets, market data, account management
"""

import requests
import logging
import os
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit
from core.security.auth import require_active_system

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "smarkets.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

SMARKETS_BASE = "https://api.smarkets.com/v3"
SMARKETS_KEY = os.getenv("SMARKETS_API_KEY", "")

HEADERS = {
    "Authorization": f"Bearer {SMARKETS_KEY}",
    "Content-Type": "application/json",
    "Accept": "application/json"
}


def _get(endpoint: str, params: dict = None) -> dict | None:
    if not SMARKETS_KEY:
        logger.warning("SMARKETS_API_KEY not set.")
        return None
    try:
        r = requests.get(
            f"{SMARKETS_BASE}{endpoint}",
            params=params,
            headers=HEADERS,
            timeout=10
        )
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"Smarkets GET {endpoint}: {e}")
        return None


def _post(endpoint: str, data: dict) -> dict | None:
    if not SMARKETS_KEY:
        return None
    try:
        r = requests.post(
            f"{SMARKETS_BASE}{endpoint}",
            json=data,
            headers=HEADERS,
            timeout=10
        )
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"Smarkets POST {endpoint}: {e}")
        return None


# ── Events & Markets ──────────────────────────────────────
def get_events(sport: str = "football",
               state: str = "upcoming",
               limit: int = 50) -> list:
    """Get upcoming events. sport: football, tennis, basketball, etc."""
    data = _get("/events/", {
        "type": sport,
        "state": state,
        "limit": limit
    })
    return data.get("events", []) if data else []


def get_markets(event_id: str) -> list:
    """Get all markets for an event."""
    data = _get(f"/events/{event_id}/markets/")
    return data.get("markets", []) if data else []


def get_quotes(market_id: str) -> dict | None:
    """
    Get back/lay quotes for a market.
    This is the live order book — best back and lay prices.
    """
    return _get(f"/markets/{market_id}/quotes/")


def get_runner_quotes(market_id: str) -> list:
    """
    Parse runner quotes into clean back/lay format.
    Lower commission than Betfair = better for automated trading.
    """
    data = get_quotes(market_id)
    if not data:
        return []

    runners = []
    for contract in data.get("contracts", []):
        try:
            bids = contract.get("bids", [])   # Back prices (someone wants to back)
            offers = contract.get("offers", [])  # Lay prices (someone wants to lay)
            runners.append({
                "contract_id": contract.get("id"),
                "name": contract.get("name"),
                "best_back": float(bids[0]["price"]) / 100 if bids else None,
                "best_back_qty": float(bids[0]["quantity"]) if bids else 0,
                "best_lay": float(offers[0]["price"]) / 100 if offers else None,
                "best_lay_qty": float(offers[0]["quantity"]) if offers else 0,
                "last_traded": contract.get("last_traded_price"),
                "volume": contract.get("volume_matched"),
            })
        except (IndexError, KeyError, TypeError):
            continue
    return runners


# ── Account ────────────────────────────────────────────────
def get_account() -> dict | None:
    """Get account details and balance."""
    return _get("/accounts/self/")


def get_balance() -> float:
    """Get available balance."""
    data = get_account()
    try:
        return float(data["account"]["cash_available"]) / 100
    except (KeyError, TypeError):
        return 0.0


# ── Order Placement ────────────────────────────────────────
@require_active_system
def place_order(market_id: str, contract_id: str,
                side: str, price: float,
                quantity: float) -> dict:
    """
    Place a back or lay order on Smarkets.
    side: 'buy' (back) or 'sell' (lay)
    price: decimal odds * 100 (e.g. 2.5 = 250)
    quantity: stake in pence (e.g. £10 = 1000)
    """
    data = {
        "market_id": market_id,
        "contract_id": contract_id,
        "side": side,
        "price": int(price * 100),
        "quantity": int(quantity * 100)
    }
    result = _post("/orders/", data)
    if result:
        log_audit("smarkets_order", "agent4",
                  f"{side.upper()} {contract_id} @ {price} x £{quantity}")
        logger.info(f"Order placed: {side} {contract_id} @ {price}")
    return result or {"error": "Order failed"}


@require_active_system
def cancel_order(order_id: str) -> dict:
    """Cancel an open order."""
    try:
        r = requests.delete(
            f"{SMARKETS_BASE}/orders/{order_id}/",
            headers=HEADERS,
            timeout=10
        )
        r.raise_for_status()
        log_audit("smarkets_cancel", "agent4", f"Cancelled order {order_id}")
        return {"status": "cancelled"}
    except requests.RequestException as e:
        logger.error(f"cancel_order {order_id}: {e}")
        return {"error": str(e)}


def get_open_orders() -> list:
    """Get all currently open/unmatched orders."""
    data = _get("/orders/", {"status": "unmatched"})
    return data.get("orders", []) if data else []


def get_order_history(limit: int = 100) -> list:
    """Get historical matched orders — for PnL tracking."""
    data = _get("/orders/", {"status": "matched", "limit": limit})
    return data.get("orders", []) if data else []


# ── Betfair vs Smarkets Arbitrage ─────────────────────────
def compare_with_betfair(market_id_smarkets: str,
                          runners_betfair: list) -> list:
    """
    Find arbitrage between Smarkets and Betfair.
    Both are exchanges — back on one, lay on the other.
    Smarkets: 2% commission | Betfair: 5% commission
    """
    smarkets_runners = get_runner_quotes(market_id_smarkets)
    if not smarkets_runners or not runners_betfair:
        return []

    opportunities = []
    for sm_runner in smarkets_runners:
        for bf_runner in runners_betfair:
            # Match runners by similar names or IDs
            sm_back = sm_runner.get("best_back")
            bf_lay = bf_runner.get("best_lay_price")

            if not sm_back or not bf_lay:
                continue

            # Arb: back on Smarkets at higher price, lay on Betfair
            if sm_back > bf_lay:
                # Account for commission
                sm_net = sm_back * 0.98  # 2% Smarkets commission
                bf_net = bf_lay * 1.05   # 5% Betfair commission
                profit_pct = ((sm_net - bf_net) / bf_net) * 100

                if profit_pct > 0.5:
                    opportunities.append({
                        "type": "exchange_arb",
                        "back_exchange": "smarkets",
                        "lay_exchange": "betfair",
                        "sm_runner": sm_runner.get("name"),
                        "bf_selection": bf_runner.get("selection_id"),
                        "back_price": sm_back,
                        "lay_price": bf_lay,
                        "back_net_after_commission": round(sm_net, 4),
                        "lay_net_after_commission": round(bf_net, 4),
                        "profit_pct": round(profit_pct, 2),
                        "detected_at": datetime.utcnow().isoformat()
                    })

    return sorted(opportunities, key=lambda x: x["profit_pct"], reverse=True)


if __name__ == "__main__":
    print("Smarkets Exchange API")
    print(f"API Key: {'✅ Set' if SMARKETS_KEY else '❌ Set SMARKETS_API_KEY in .env'}")
    print("\nAdvantages over Betfair:")
    print("  • 2% commission vs Betfair's 5%")
    print("  • Official API — fully supported")
    print("  • Back AND lay bets (exchange model)")
    print("  • Great for matched betting with Betfair")
    print("\nRegister at: smarkets.com/developers")

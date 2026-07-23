"""
smart-alpha/core/agents/agent3_volume_monitor.py
Agent 3 — Real-Time Volume Spike Monitor

Continuously watches Polymarket order books for unusual volume activity.
When a spike is detected, cross-references with elite wallet activity
(from Agent 1) to determine if smart money is behind it.

If yes → high-priority signal to Agent 4 (Kelly sizer).
"""

import time
import logging
import threading
import statistics
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict, deque

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit
from core.data.polymarket import (
    fetch_active_markets, fetch_market_trades, fetch_order_book
)
from core.security.auth import require_active_system, is_system_active

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "agent3.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# Volume history per market (rolling 30-minute window)
VOLUME_HISTORY = defaultdict(lambda: deque(maxlen=30))
SPIKE_THRESHOLD = 3.0  # Volume must be 3x rolling average to trigger
MIN_ABSOLUTE_VOLUME = 500.0  # Minimum $500 to matter


def get_elite_wallets_set() -> set:
    """Load elite wallet addresses into a set for O(1) lookup."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT wallet_address FROM elite_wallets WHERE is_active = 1
    """).fetchall()
    conn.close()
    return {r["wallet_address"].lower() for r in rows}


def detect_spike(market_id: str, current_volume: float) -> dict | None:
    """
    Detect if current volume represents a spike.
    Returns spike info or None.
    """
    history = VOLUME_HISTORY[market_id]

    if len(history) < 5:
        history.append(current_volume)
        return None

    baseline = statistics.mean(history)
    if baseline == 0:
        history.append(current_volume)
        return None

    ratio = current_volume / baseline
    history.append(current_volume)

    if ratio >= SPIKE_THRESHOLD and current_volume >= MIN_ABSOLUTE_VOLUME:
        return {
            "market_id": market_id,
            "current_volume": round(current_volume, 2),
            "baseline_volume": round(baseline, 2),
            "spike_ratio": round(ratio, 2),
            "detected_at": datetime.utcnow().isoformat()
        }
    return None


def check_elite_wallet_involvement(market_id: str,
                                      elite_wallets: set) -> dict:
    """
    Check if any elite wallets are trading this market recently.
    Returns dict with involvement details.
    """
    try:
        recent_trades = fetch_market_trades(market_id, limit=50)
    except Exception as e:
        logger.error(f"fetch_market_trades {market_id}: {e}")
        return {"involved": False}

    involved_wallets = []
    for trade in recent_trades:
        wallet = (trade.get("maker") or trade.get("taker") or "").lower()
        if wallet in elite_wallets:
            involved_wallets.append({
                "wallet": wallet,
                "size": trade.get("size", 0),
                "side": trade.get("side", ""),
                "time": trade.get("timestamp", "")
            })

    return {
        "involved": len(involved_wallets) > 0,
        "count": len(involved_wallets),
        "wallets": involved_wallets[:5]  # top 5
    }


def store_volume_spike(spike: dict, elite_involvement: dict,
                         market_data: dict = None):
    """Persist detected spike to database."""
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO volume_spikes
                (market_id, market_question, spike_time, volume_before,
                 volume_after, spike_ratio, smart_wallet_involved,
                 wallet_address)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            spike["market_id"],
            (market_data or {}).get("question", ""),
            spike["detected_at"],
            spike["baseline_volume"],
            spike["current_volume"],
            spike["spike_ratio"],
            1 if elite_involvement.get("involved") else 0,
            (elite_involvement.get("wallets", [{}])[0].get("wallet", "")
             if elite_involvement.get("wallets") else "")
        ))
        conn.commit()
    except Exception as e:
        logger.error(f"store_volume_spike: {e}")
    finally:
        conn.close()


@require_active_system
def scan_once(elite_wallets: set = None) -> list:
    """
    Single scan pass: check current volumes across all active markets.
    Returns list of detected spikes.
    """
    if elite_wallets is None:
        elite_wallets = get_elite_wallets_set()

    detected_spikes = []
    try:
        markets = fetch_active_markets(limit=50)
    except Exception as e:
        logger.error(f"fetch_active_markets: {e}")
        return []

    for market in markets:
        market_id = market.get("id") or market.get("conditionId")
        if not market_id:
            continue

        current_volume = float(market.get("volume", 0) or 0)
        spike = detect_spike(str(market_id), current_volume)

        if spike:
            involvement = check_elite_wallet_involvement(
                str(market_id), elite_wallets
            )
            spike["elite_involvement"] = involvement
            spike["priority"] = "HIGH" if involvement["involved"] else "MEDIUM"
            store_volume_spike(spike, involvement, market)
            detected_spikes.append(spike)

            log_msg = (
                f"SPIKE: {market_id[:12]}... {spike['spike_ratio']}x volume"
                + (f" — {involvement['count']} elite wallets involved!"
                   if involvement["involved"] else "")
            )
            logger.info(log_msg)
            print(f"   🎯 {log_msg}")

    return detected_spikes


@require_active_system
def run_agent3_continuous(scan_interval_seconds: int = 60,
                            max_scans: int = None):
    """
    Continuously monitor volume spikes.
    Runs until kill switch triggered or max_scans reached.
    """
    print("🤖 Agent 3: Real-time volume monitoring started...")
    print(f"   Scan interval: {scan_interval_seconds}s")
    print(f"   Spike threshold: {SPIKE_THRESHOLD}x baseline")
    print("   Press Ctrl+C to stop.\n")

    elite_wallets = get_elite_wallets_set()
    print(f"   Loaded {len(elite_wallets)} elite wallets from watchlist\n")

    scan_count = 0
    total_spikes = 0

    while is_system_active():
        try:
            scan_count += 1
            print(f"--- Scan #{scan_count} "
                  f"[{datetime.utcnow().strftime('%H:%M:%S')}] ---")

            spikes = scan_once(elite_wallets)
            total_spikes += len(spikes)

            if spikes:
                print(f"   Total spikes this cycle: {len(spikes)}")
            print()

            if max_scans and scan_count >= max_scans:
                break

            time.sleep(scan_interval_seconds)

        except KeyboardInterrupt:
            print("\n👋 Agent 3 stopped.")
            break
        except Exception as e:
            logger.error(f"Scan cycle error: {e}")
            time.sleep(10)

    log_audit(
        "agent3_session_end", "agent3",
        f"Scans: {scan_count}, Spikes detected: {total_spikes}"
    )


def get_recent_spikes(hours: int = 24) -> list:
    """Get spike history from database."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM volume_spikes
        WHERE spike_time >= datetime('now', ?)
        ORDER BY spike_ratio DESC
    """, (f'-{hours} hours',)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    from core.database.db import init_db, extend_db
    init_db(); extend_db()
    print("=" * 60)
    print("  AGENT 3 — Volume Spike Monitor")
    print("=" * 60)
    # Run 3 test scans
    run_agent3_continuous(scan_interval_seconds=30, max_scans=3)

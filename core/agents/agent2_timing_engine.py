"""
smart-alpha/core/agents/agent2_timing_engine.py
Agent 2 — Timing Reverse Engineer

Analyzes WHEN elite wallets make their moves relative to market events.
Discovers patterns like:
- Wallet X consistently buys 4-6 hours before volume spikes
- Wallet Y trades on Tuesdays 30% more than other days
- Wallet Z exits positions 2 days before market resolution

Feeds signals to Agent 4 (Kelly sizer) with confidence scores.
"""

import logging
import statistics
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit
from core.data.polymarket import fetch_wallet_trades, fetch_market_by_id
from core.security.auth import require_active_system

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "agent2.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

MIN_TRADES_FOR_PATTERN = 15
MIN_CONFIDENCE = 0.60


def analyze_wallet_timing(wallet_address: str,
                            trades: list) -> dict:
    """
    Analyze a single wallet's timing patterns.
    Returns dict with detected patterns and confidence.
    """
    if not trades or len(trades) < MIN_TRADES_FOR_PATTERN:
        return {}

    hour_counts = defaultdict(int)
    day_counts = defaultdict(int)
    lead_times = []
    market_activity = defaultdict(list)

    for trade in trades:
        try:
            ts = trade.get("timestamp") or trade.get("time")
            if not ts:
                continue

            trade_time = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            hour_counts[trade_time.hour] += 1
            day_counts[trade_time.strftime("%A")] += 1

            market_id = trade.get("market") or trade.get("marketId")
            if market_id:
                market_activity[market_id].append(trade_time)

            # Calculate lead time before resolution
            resolution = trade.get("resolutionTime")
            if resolution:
                res_time = datetime.fromisoformat(
                    str(resolution).replace("Z", "+00:00")
                )
                lead_hours = (res_time - trade_time).total_seconds() / 3600
                if 0 < lead_hours < 720:  # Within 30 days
                    lead_times.append(lead_hours)
        except (ValueError, TypeError, KeyError):
            continue

    # Best hour to trade
    peak_hour = max(hour_counts, key=hour_counts.get) if hour_counts else None
    peak_hour_pct = (
        (hour_counts[peak_hour] / sum(hour_counts.values())) * 100
        if peak_hour is not None else 0
    )

    # Best day to trade
    peak_day = max(day_counts, key=day_counts.get) if day_counts else None
    peak_day_pct = (
        (day_counts[peak_day] / sum(day_counts.values())) * 100
        if peak_day else 0
    )

    # Average lead time
    avg_lead = (statistics.mean(lead_times) if lead_times else 0)
    lead_stability = (
        1 - (statistics.stdev(lead_times) / avg_lead)
        if len(lead_times) > 1 and avg_lead > 0
        else 0
    )
    lead_stability = max(0, min(1, lead_stability))

    # Confidence — how consistent are the patterns?
    hour_uniformity = 1 - (peak_hour_pct / 100)
    day_uniformity = 1 - (peak_day_pct / 100)
    confidence = round(
        (max(0, 1 - hour_uniformity) * 0.3 +
         max(0, 1 - day_uniformity) * 0.2 +
         lead_stability * 0.5),
        2
    )

    return {
        "wallet": wallet_address,
        "total_trades_analyzed": len(trades),
        "peak_hour_utc": peak_hour,
        "peak_hour_frequency_pct": round(peak_hour_pct, 1),
        "peak_day": peak_day,
        "peak_day_frequency_pct": round(peak_day_pct, 1),
        "avg_lead_hours_before_resolution": round(avg_lead, 1),
        "lead_time_stability": round(lead_stability, 2),
        "confidence": confidence,
        "pattern_detected": confidence >= MIN_CONFIDENCE,
        "sample_size": len(trades),
        "analyzed_at": datetime.utcnow().isoformat()
    }


def store_timing_pattern(pattern: dict):
    """Persist detected timing pattern to database."""
    if not pattern or not pattern.get("pattern_detected"):
        return
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO timing_patterns
                (wallet_address, avg_lead_minutes, typical_trade_hour,
                 typical_trade_day, confidence_score, sample_count)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            pattern["wallet"],
            pattern["avg_lead_hours_before_resolution"] * 60,
            pattern["peak_hour_utc"],
            pattern["peak_day"],
            pattern["confidence"],
            pattern["sample_size"]
        ))
        conn.commit()
    except Exception as e:
        logger.error(f"store_timing_pattern: {e}")
    finally:
        conn.close()


def is_wallet_likely_active_now() -> list:
    """
    Check which elite wallets are likely to be active in the current hour.
    Returns list of wallets whose peak_hour matches now.
    """
    now_hour = datetime.utcnow().hour
    now_day = datetime.utcnow().strftime("%A")

    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM timing_patterns
        WHERE (typical_trade_hour = ? OR typical_trade_day = ?)
          AND confidence_score >= ?
        ORDER BY confidence_score DESC
    """, (now_hour, now_day, MIN_CONFIDENCE)).fetchall()
    conn.close()

    return [dict(r) for r in rows]


@require_active_system
def run_agent2(max_wallets: int = 50) -> list:
    """
    Agent 2 main entry: analyze timing patterns for all elite wallets.
    """
    print("🤖 Agent 2: Reverse-engineering wallet timing...")
    logger.info("Agent 2 started.")

    conn = get_connection()
    wallets = conn.execute("""
        SELECT wallet_address FROM elite_wallets
        WHERE is_active = 1
        ORDER BY sharpe_score DESC
        LIMIT ?
    """, (max_wallets,)).fetchall()
    conn.close()

    if not wallets:
        print("   ⚠️  No elite wallets found. Run Agent 1 first.")
        return []

    patterns = []
    for row in wallets:
        wallet = row["wallet_address"]
        try:
            trades = fetch_wallet_trades(wallet, limit=100)
            if not trades:
                continue
            pattern = analyze_wallet_timing(wallet, trades)
            if pattern:
                store_timing_pattern(pattern)
                patterns.append(pattern)
                if pattern["pattern_detected"]:
                    logger.info(
                        f"Pattern found: {wallet[:10]}... "
                        f"peak hour={pattern['peak_hour_utc']} "
                        f"day={pattern['peak_day']} "
                        f"confidence={pattern['confidence']}"
                    )
        except Exception as e:
            logger.error(f"analyze {wallet}: {e}")

    detected = sum(1 for p in patterns if p.get("pattern_detected"))
    log_audit(
        "agent2_scan", "agent2",
        f"Analyzed {len(patterns)} wallets, {detected} patterns detected"
    )
    print(f"   ✅ Agent 2 complete: {detected}/{len(patterns)} patterns detected")
    return patterns


if __name__ == "__main__":
    from core.database.db import init_db, extend_db
    init_db(); extend_db()
    print("=" * 60)
    print("  AGENT 2 — Timing Engine")
    print("=" * 60)
    patterns = run_agent2(max_wallets=10)
    active = is_wallet_likely_active_now()
    print(f"\n{len(active)} wallets likely active right now.")

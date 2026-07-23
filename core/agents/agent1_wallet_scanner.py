"""
smart-alpha/core/agents/agent1_wallet_scanner.py
Agent 1 — Identifies consistently winning wallets across Polymarket traders
"""

import time
import logging
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit
from core.data.polymarket import fetch_top_traders, fetch_wallet_trades
from core.security.auth import require_active_system

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "agent1.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# ── Thresholds ──────────────────────────────────────────────
MIN_TRADES = 20           # Minimum trades to be considered
MIN_WIN_RATE = 0.60       # 60%+ win rate
MIN_ROI = 0.15            # 15%+ ROI
MIN_SHARPE = 1.0          # Sharpe-like score threshold


# ── Wallet Scoring ──────────────────────────────────────────
def calculate_wallet_score(trades: list) -> dict:
    """
    Analyze a wallet's trade history and return performance metrics.
    Returns dict with win_rate, roi, sharpe_score, total_pnl etc.
    """
    if not trades:
        return {}

    total = len(trades)
    wins = 0
    total_pnl = 0.0
    returns = []

    for trade in trades:
        try:
            # Extract trade outcome
            size = float(trade.get("size", 0) or 0)
            price = float(trade.get("price", 0) or 0)
            outcome = trade.get("outcome", "")
            resolved = trade.get("resolved", False)

            if not resolved or size == 0:
                continue

            # Calculate PnL
            if outcome in ["YES", "1", "true", True]:
                pnl = size * (1 - price)  # Won: paid price, got $1
                wins += 1
            else:
                pnl = -size * price  # Lost: paid price, got $0

            total_pnl += pnl
            if price > 0:
                returns.append(pnl / (size * price))

        except (ValueError, TypeError):
            continue

    if total == 0:
        return {}

    win_rate = wins / total
    roi = total_pnl / max(abs(total_pnl), 1)

    # Sharpe-like score (mean return / std deviation)
    if len(returns) > 1:
        mean_r = sum(returns) / len(returns)
        variance = sum((r - mean_r) ** 2 for r in returns) / len(returns)
        std_r = variance ** 0.5
        sharpe = mean_r / std_r if std_r > 0 else 0
    else:
        sharpe = 0.0

    return {
        "total_trades": total,
        "winning_trades": wins,
        "win_rate": round(win_rate, 4),
        "total_pnl": round(total_pnl, 4),
        "roi_pct": round(roi * 100, 2),
        "sharpe_score": round(sharpe, 4),
    }


def is_elite_wallet(metrics: dict) -> bool:
    """Determine if a wallet qualifies as elite based on metrics."""
    if not metrics:
        return False
    return (
        metrics.get("total_trades", 0) >= MIN_TRADES
        and metrics.get("win_rate", 0) >= MIN_WIN_RATE
        and metrics.get("roi_pct", 0) >= MIN_ROI * 100
        and metrics.get("sharpe_score", 0) >= MIN_SHARPE
    )


# ── Database Operations ─────────────────────────────────────
def store_elite_wallet(wallet_address: str, metrics: dict):
    """Save or update an elite wallet in the database."""
    conn = get_connection()
    conn.execute("""
        INSERT INTO elite_wallets
            (wallet_address, total_trades, winning_trades, win_rate,
             total_pnl, roi_pct, sharpe_score, first_seen, last_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(wallet_address) DO UPDATE SET
            total_trades=excluded.total_trades,
            winning_trades=excluded.winning_trades,
            win_rate=excluded.win_rate,
            total_pnl=excluded.total_pnl,
            roi_pct=excluded.roi_pct,
            sharpe_score=excluded.sharpe_score,
            last_seen=excluded.last_seen,
            updated_at=CURRENT_TIMESTAMP
    """, (
        wallet_address,
        metrics["total_trades"],
        metrics["winning_trades"],
        metrics["win_rate"],
        metrics["total_pnl"],
        metrics["roi_pct"],
        metrics["sharpe_score"],
        datetime.utcnow().isoformat(),
        datetime.utcnow().isoformat(),
    ))
    conn.commit()
    conn.close()


def get_elite_wallets(min_win_rate: float = MIN_WIN_RATE) -> list:
    """Retrieve current elite wallet watchlist from DB."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM elite_wallets
        WHERE win_rate >= ? AND is_active = 1
        ORDER BY sharpe_score DESC, win_rate DESC
    """, (min_win_rate,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Main Agent Logic ────────────────────────────────────────
@require_active_system
def run_agent1(max_wallets: int = 500):
    """
    Agent 1 main loop:
    1. Fetch top traders from Polymarket
    2. Analyze each wallet's trade history
    3. Score and filter for elite wallets
    4. Store watchlist in database
    """
    print("🤖 Agent 1: Starting wallet scan...")
    logger.info("Agent 1 started.")

    # Step 1: Get top traders
    top_traders = fetch_top_traders(limit=100)
    if not top_traders:
        logger.warning("No traders fetched. Check Polymarket connection.")
        print("⚠️  No traders fetched.")
        return []

    print(f"   Found {len(top_traders)} top traders to analyze...")

    elite_count = 0
    scanned = 0

    for trader in top_traders[:max_wallets]:
        try:
            wallet = trader.get("address") or trader.get("maker", "")
            if not wallet:
                continue

            # Step 2: Fetch wallet's trade history
            trades = fetch_wallet_trades(wallet, limit=200)
            scanned += 1

            # Step 3: Score the wallet
            metrics = calculate_wallet_score(trades)
            if not metrics:
                continue

            # Step 4: Filter elite wallets
            if is_elite_wallet(metrics):
                store_elite_wallet(wallet, metrics)
                elite_count += 1
                logger.info(
                    f"Elite wallet found: {wallet[:10]}... "
                    f"WR={metrics['win_rate']:.1%} ROI={metrics['roi_pct']:.1f}%"
                )

            time.sleep(0.3)  # Rate limit compliance

        except Exception as e:
            logger.error(f"Error processing wallet {trader}: {e}")
            continue

    # Log to audit trail
    log_audit(
        event_type="agent1_scan",
        actor="agent1",
        description=f"Scanned {scanned} wallets, found {elite_count} elite."
    )

    print(f"✅ Agent 1 complete: {elite_count} elite wallets found from {scanned} scanned.")
    logger.info(f"Agent 1 complete: {elite_count}/{scanned} elite wallets.")

    return get_elite_wallets()


if __name__ == "__main__":
    from core.database.db import init_db
    init_db()
    wallets = run_agent1(max_wallets=10)
    print(f"\nElite wallets in watchlist: {len(wallets)}")
    for w in wallets[:3]:
        print(f"  {w['wallet_address'][:12]}... WR={w['win_rate']:.1%} Sharpe={w['sharpe_score']:.2f}")

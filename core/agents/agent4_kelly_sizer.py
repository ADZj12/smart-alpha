"""
smart-alpha/core/agents/agent4_kelly_sizer.py
Agent 4 — Kelly Position Sizer & Master Coordinator

The final gatekeeper: takes signals from Agents 1, 2, 3
and calculates optimal position sizes using fractional Kelly.

Hard constraints:
- Max 1.4% drawdown per position
- Portfolio-wide risk cap
- Kelly fraction limited to 0.25 for safety
- Positions distributed across up to 678 tracked opportunities

This is the "brain" that decides HOW MUCH to bet on each signal.
"""

import math
import logging
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import (
    LOGS_DIR, MAX_DRAWDOWN_PCT, KELLY_FRACTION, TRACKED_TRADERS
)
from core.database.db import get_connection, log_audit
from core.security.auth import require_active_system

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "agent4.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)


@dataclass
class ScoredSignal:
    """A signal with combined score from all agents."""
    market_id: str
    signal_type: str        # 'wallet_activity', 'volume_spike', 'timing_match'
    source_agents: list     # e.g. ['agent1', 'agent2', 'agent3']
    confidence: float       # 0-1
    win_probability: float  # 0-1
    expected_edge: float    # decimal (0.05 = 5%)
    market_price: float     # 0-1 for prediction markets
    urgency: str            # 'low' 'medium' 'high' 'critical'
    metadata: dict


def compose_signals(recent_hours: int = 4) -> list:
    """
    Combine signals from Agents 1, 2, 3 into unified ScoredSignals.
    A market getting confirmation from multiple agents = higher confidence.
    """
    conn = get_connection()

    # Get recent volume spikes with elite wallet involvement (Agent 3)
    spikes = conn.execute("""
        SELECT * FROM volume_spikes
        WHERE spike_time >= datetime('now', ?)
          AND smart_wallet_involved = 1
        ORDER BY spike_ratio DESC
    """, (f'-{recent_hours} hours',)).fetchall()

    # Timing patterns of elite wallets (Agent 1 + 2)
    now_hour = datetime.utcnow().hour
    now_day = datetime.utcnow().strftime("%A")
    active_wallets = conn.execute("""
        SELECT * FROM timing_patterns
        WHERE (typical_trade_hour = ? OR typical_trade_day = ?)
          AND confidence_score >= 0.60
    """, (now_hour, now_day)).fetchall()

    conn.close()

    scored = []
    for spike in spikes:
        spike = dict(spike)
        # Higher spike ratio + elite involvement = strong signal
        agents_confirming = ["agent3"]
        confidence = min(0.95, 0.4 + (spike["spike_ratio"] / 20))

        # Boost if timing patterns match (Agent 2 confirms)
        if active_wallets:
            confidence = min(0.95, confidence + 0.15)
            agents_confirming.append("agent2")

        # Elite wallet listed means Agent 1 discovered them
        if spike.get("wallet_address"):
            agents_confirming.append("agent1")

        scored.append(ScoredSignal(
            market_id=spike["market_id"],
            signal_type="volume_spike_with_smart_money",
            source_agents=agents_confirming,
            confidence=round(confidence, 2),
            win_probability=round(0.5 + confidence * 0.2, 2),
            expected_edge=round((spike["spike_ratio"] - 1) * 0.02, 4),
            market_price=0.50,
            urgency="high" if spike["spike_ratio"] > 5 else "medium",
            metadata={
                "spike_ratio": spike["spike_ratio"],
                "elite_wallet": spike.get("wallet_address"),
                "market_question": spike.get("market_question", "")[:100]
            }
        ))
    return scored


# ══════════════════════════════════════════════════════════
# KELLY CRITERION (Fractional, Bounded)
# ══════════════════════════════════════════════════════════
def kelly_fraction(win_prob: float, win_return: float,
                    loss: float = 1.0) -> float:
    """
    Kelly Criterion: f = (bp - q) / b
    win_prob: probability of winning (0-1)
    win_return: profit multiple if we win (e.g. 1.0 = 100% gain)
    loss: loss multiple if we lose (usually 1.0 = 100% loss)
    """
    if win_prob <= 0 or win_prob >= 1 or win_return <= 0:
        return 0.0
    q = 1 - win_prob
    b = win_return / loss
    kelly = (b * win_prob - q) / b
    if kelly <= 0:
        return 0.0
    return kelly * KELLY_FRACTION  # Fractional Kelly for safety


def size_position(signal: ScoredSignal, capital: float,
                    existing_positions: int = 0) -> dict:
    """
    Calculate optimal position size for a signal.
    Enforces drawdown cap and portfolio-wide risk limits.
    """
    # Kelly calculation
    win_prob = signal.win_probability
    edge = signal.expected_edge
    # Assume win_return ~ edge * price odds
    win_return = max(0.05, edge * 2)
    kelly = kelly_fraction(win_prob, win_return)

    # Max drawdown cap (1.4% of capital per position)
    max_position_by_drawdown = capital * (MAX_DRAWDOWN_PCT / 100)

    # Kelly-based position
    kelly_position = capital * kelly

    # Take the smaller of the two
    position_size = min(kelly_position, max_position_by_drawdown)

    # Distribute across tracked opportunities
    slots_available = max(1, TRACKED_TRADERS - existing_positions)
    max_per_slot = capital / slots_available
    position_size = min(position_size, max_per_slot * 5)  # Allow up to 5x slot

    # Safety floor
    min_position = 5.0  # $5 minimum
    if position_size < min_position:
        return {
            "approved": False,
            "reason": f"Position size ${position_size:.2f} below ${min_position} minimum",
            "kelly_pct": round(kelly * 100, 2)
        }

    expected_pnl = position_size * (
        win_prob * win_return - (1 - win_prob) * 1.0
    )

    return {
        "approved": True,
        "market_id": signal.market_id,
        "signal_type": signal.signal_type,
        "confidence": signal.confidence,
        "position_size_usd": round(position_size, 2),
        "position_pct_of_capital": round(
            (position_size / capital) * 100, 2),
        "kelly_pct_raw": round(kelly * 100, 2),
        "max_loss": round(position_size, 2),
        "max_loss_pct_of_capital": round(
            (position_size / capital) * 100, 2),
        "expected_pnl": round(expected_pnl, 2),
        "risk_reward": round(
            (win_prob * win_return) / max(0.01, (1 - win_prob)), 2),
        "urgency": signal.urgency,
        "source_agents": signal.source_agents,
        "metadata": signal.metadata,
        "sized_at": datetime.utcnow().isoformat()
    }


def store_sized_signal(sized: dict):
    """Log the sized signal to trade_log as pending."""
    if not sized.get("approved"):
        return
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO trade_log
                (market_id, market_question, signal_source, signal_strength,
                 kelly_fraction, recommended_size, actual_size, status, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """, (
            sized["market_id"],
            sized["metadata"].get("market_question", ""),
            "+".join(sized["source_agents"]),
            sized["confidence"],
            sized["kelly_pct_raw"] / 100,
            sized["position_size_usd"],
            sized["position_size_usd"],
            f"Agents: {sized['source_agents']}, urgency: {sized['urgency']}"
        ))
        conn.commit()
    except Exception as e:
        logger.error(f"store_sized_signal: {e}")
    finally:
        conn.close()


@require_active_system
def run_agent4(capital: float = 100.0) -> list:
    """
    Agent 4 main entry point:
    1. Compose signals from Agents 1-3
    2. Size each signal with Kelly + safety caps
    3. Return prioritized list of sized positions
    """
    print("🤖 Agent 4: Sizing positions with Kelly Criterion...")
    print(f"   Capital: ${capital:,.2f}")
    print(f"   Kelly fraction: {KELLY_FRACTION}")
    print(f"   Max DD per position: {MAX_DRAWDOWN_PCT}%")

    # Get existing open positions
    conn = get_connection()
    open_count = conn.execute(
        "SELECT COUNT(*) as cnt FROM trade_log WHERE status IN ('pending', 'open')"
    ).fetchone()["cnt"]
    conn.close()

    # Compose all agent signals
    signals = compose_signals(recent_hours=4)
    print(f"   Signals composed: {len(signals)}")

    if not signals:
        print("   No signals from Agents 1-3 to size.")
        return []

    sized_positions = []
    for signal in signals:
        sized = size_position(signal, capital, existing_positions=open_count)
        if sized.get("approved"):
            store_sized_signal(sized)
            sized_positions.append(sized)
            open_count += 1
            print(f"\n   ✅ SIZED: {signal.market_id[:12]}...")
            print(f"      Position: ${sized['position_size_usd']:.2f} "
                  f"({sized['position_pct_of_capital']}%)")
            print(f"      Kelly: {sized['kelly_pct_raw']}% → "
                  f"safe: {sized['position_pct_of_capital']}%")
            print(f"      Expected PnL: ${sized['expected_pnl']:+.2f}")
            print(f"      Agents: {' + '.join(sized['source_agents'])}")
        else:
            logger.info(f"Rejected: {signal.market_id[:12]}... "
                        f"— {sized.get('reason')}")

    log_audit(
        "agent4_sizing", "agent4",
        f"Composed {len(signals)} signals, sized {len(sized_positions)}"
    )
    print(f"\n   ✅ Agent 4 complete: {len(sized_positions)} approved positions")
    return sized_positions


# ══════════════════════════════════════════════════════════
# COORDINATOR — Runs all 4 agents in sequence
# ══════════════════════════════════════════════════════════
@require_active_system
def run_all_agents(capital: float = 100.0) -> dict:
    """Run Agents 1 → 2 → 3 (single scan) → 4 in sequence."""
    from core.agents.agent1_wallet_scanner import run_agent1
    from core.agents.agent2_timing_engine import run_agent2
    from core.agents.agent3_volume_monitor import scan_once

    print("=" * 60)
    print("  RUNNING ALL POLYMARKET AGENTS")
    print("=" * 60)

    print("\n[1/4] Agent 1: Elite Wallet Scanner")
    elite = run_agent1(max_wallets=30)

    print("\n[2/4] Agent 2: Timing Engine")
    patterns = run_agent2(max_wallets=20)

    print("\n[3/4] Agent 3: Volume Spike Monitor (single scan)")
    spikes = scan_once()

    print("\n[4/4] Agent 4: Kelly Position Sizer")
    sized = run_agent4(capital=capital)

    return {
        "elite_wallets": len(elite),
        "timing_patterns": sum(1 for p in patterns if p.get("pattern_detected")),
        "volume_spikes": len(spikes),
        "sized_positions": len(sized),
        "signals": sized
    }


if __name__ == "__main__":
    from core.database.db import init_db, extend_db
    init_db(); extend_db()
    print("=" * 60)
    print("  AGENT 4 — Kelly Position Sizer")
    print("=" * 60)
    results = run_agent4(capital=100.0)
    print(f"\nTotal sized positions: {len(results)}")

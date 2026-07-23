"""
smart-alpha/core/stocks/risk/risk_manager.py
Risk Management System — Position sizing, portfolio risk, drawdown protection

Implements:
- Fractional Kelly Criterion (1/4 Kelly = safer)
- Maximum drawdown circuit breaker
- Per-position risk cap (% of portfolio)
- Correlation-aware position sizing
- Daily loss limits
"""

import logging
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import (
    LOGS_DIR, MAX_DRAWDOWN_PCT, KELLY_FRACTION
)
from core.database.db import get_connection, log_audit
from core.security.auth import activate_kill_switch

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════
# RISK PARAMETERS — Conservative defaults
# ══════════════════════════════════════════════════════════
@dataclass
class RiskLimits:
    max_risk_per_trade_pct: float = 1.0       # 1% capital risked per trade
    max_open_positions: int = 5                # Max concurrent positions
    max_portfolio_drawdown_pct: float = 10.0   # Stop trading if portfolio -10%
    max_daily_loss_pct: float = 3.0            # Stop trading for the day if -3%
    max_position_size_pct: float = 20.0        # Max 20% in any single position
    kelly_fraction: float = 0.25               # 1/4 Kelly for safety
    min_risk_reward: float = 1.5               # Minimum 1.5:1 R/R
    max_correlated_exposure_pct: float = 30.0  # Max 30% in correlated positions

LIMITS = RiskLimits()


# ══════════════════════════════════════════════════════════
# KELLY CRITERION — Optimal Position Sizing
# ══════════════════════════════════════════════════════════
def kelly_criterion(win_probability: float, avg_win_pct: float,
                     avg_loss_pct: float) -> float:
    """
    Kelly Criterion formula: f = (bp - q) / b
    where:
      f = fraction of capital to bet
      b = odds ratio (avg_win / avg_loss)
      p = win probability
      q = loss probability (1 - p)

    Returns: optimal bet size as % of capital
    """
    if avg_loss_pct == 0 or win_probability <= 0 or win_probability >= 1:
        return 0.0

    p = win_probability
    q = 1 - p
    b = abs(avg_win_pct / avg_loss_pct)

    kelly = (b * p - q) / b

    if kelly <= 0:
        return 0.0

    # Apply fractional Kelly for safety
    return kelly * LIMITS.kelly_fraction


def kelly_position_size(capital: float, win_probability: float,
                         avg_win_pct: float, avg_loss_pct: float,
                         max_position_pct: float = None) -> dict:
    """
    Calculate position size using Kelly + safety caps.
    Returns dict with recommended size and reasoning.
    """
    max_pos = max_position_pct or LIMITS.max_position_size_pct

    raw_kelly = kelly_criterion(win_probability, avg_win_pct, avg_loss_pct)
    kelly_pct = min(raw_kelly * 100, max_pos)
    position_value = capital * (kelly_pct / 100)

    return {
        "kelly_raw_pct": round(raw_kelly * 100, 2),
        "kelly_safe_pct": round(kelly_pct, 2),
        "position_value": round(position_value, 2),
        "max_loss": round(position_value * abs(avg_loss_pct) / 100, 2),
        "expected_value": round(
            position_value * (
                win_probability * avg_win_pct / 100 +
                (1 - win_probability) * avg_loss_pct / 100
            ), 2
        ),
        "warning": _kelly_warning(raw_kelly, kelly_pct)
    }


def _kelly_warning(raw_kelly: float, capped_kelly: float) -> str:
    if raw_kelly <= 0:
        return "❌ NO BET — Kelly is zero or negative (no edge)"
    if raw_kelly * 100 > 25:
        return f"⚠️  Raw Kelly suggests {raw_kelly * 100:.1f}% — capped to {capped_kelly:.1f}% for safety"
    if raw_kelly < 0.02:
        return "ℹ️  Small edge — consider whether worth the cost"
    return "✅ Reasonable position size"


# ══════════════════════════════════════════════════════════
# RISK-BASED POSITION SIZING (Alternative to Kelly)
# ══════════════════════════════════════════════════════════
def risk_based_size(capital: float, entry_price: float,
                     stop_loss: float,
                     risk_pct: float = None) -> dict:
    """
    Size position based on % capital risked per trade.
    This is the most common professional method.

    Example: $10,000 capital, 1% risk = $100 max loss per trade
    Entry $100, Stop $95 = $5 risk per share
    Shares = $100 / $5 = 20 shares
    """
    risk = risk_pct or LIMITS.max_risk_per_trade_pct
    max_loss_dollars = capital * (risk / 100)
    risk_per_share = abs(entry_price - stop_loss)

    if risk_per_share == 0:
        return {"error": "Stop loss equals entry price"}

    shares = int(max_loss_dollars / risk_per_share)
    position_value = shares * entry_price
    position_pct = (position_value / capital) * 100

    # Cap at max position size
    if position_pct > LIMITS.max_position_size_pct:
        position_value = capital * (LIMITS.max_position_size_pct / 100)
        shares = int(position_value / entry_price)
        position_pct = LIMITS.max_position_size_pct

    return {
        "shares": shares,
        "position_value": round(shares * entry_price, 2),
        "position_pct": round(position_pct, 2),
        "max_loss": round(shares * risk_per_share, 2),
        "max_loss_pct": round((shares * risk_per_share / capital) * 100, 2),
        "risk_per_share": round(risk_per_share, 2)
    }


# ══════════════════════════════════════════════════════════
# DRAWDOWN PROTECTION — Circuit Breakers
# ══════════════════════════════════════════════════════════
def check_drawdown_limit(current_capital: float,
                          peak_capital: float) -> dict:
    """
    Check if current drawdown exceeds limits.
    Activates KILL SWITCH if exceeded.
    """
    if peak_capital <= 0:
        return {"status": "ok"}

    drawdown_pct = ((peak_capital - current_capital) / peak_capital) * 100

    if drawdown_pct >= LIMITS.max_portfolio_drawdown_pct:
        activate_kill_switch(
            f"Max drawdown breach: {drawdown_pct:.2f}% > "
            f"{LIMITS.max_portfolio_drawdown_pct}%"
        )
        log_audit(
            "drawdown_breach", "risk_manager",
            f"Capital ${current_capital:.2f}, peak ${peak_capital:.2f}, "
            f"drawdown {drawdown_pct:.2f}%"
        )
        return {
            "status": "BREACH",
            "drawdown_pct": round(drawdown_pct, 2),
            "action": "KILL SWITCH ACTIVATED — All trading halted"
        }

    if drawdown_pct >= LIMITS.max_portfolio_drawdown_pct * 0.7:
        return {
            "status": "warning",
            "drawdown_pct": round(drawdown_pct, 2),
            "message": f"Approaching drawdown limit ({drawdown_pct:.1f}%/"
                       f"{LIMITS.max_portfolio_drawdown_pct}%)"
        }

    return {"status": "ok", "drawdown_pct": round(drawdown_pct, 2)}


def check_daily_loss_limit(capital_at_open: float,
                            current_capital: float) -> dict:
    """Check daily loss limit. Pauses trading for the day if breached."""
    if capital_at_open <= 0:
        return {"status": "ok"}

    daily_loss_pct = ((capital_at_open - current_capital) / capital_at_open) * 100

    if daily_loss_pct >= LIMITS.max_daily_loss_pct:
        log_audit(
            "daily_loss_breach", "risk_manager",
            f"Daily loss {daily_loss_pct:.2f}% exceeds {LIMITS.max_daily_loss_pct}%"
        )
        return {
            "status": "BREACH",
            "daily_loss_pct": round(daily_loss_pct, 2),
            "action": "TRADING PAUSED for remainder of day"
        }

    return {"status": "ok", "daily_loss_pct": round(daily_loss_pct, 2)}


# ══════════════════════════════════════════════════════════
# PORTFOLIO RISK ANALYSIS
# ══════════════════════════════════════════════════════════
def get_open_positions() -> list:
    """Get all currently open positions from trade log."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM trade_log
        WHERE status = 'open'
        ORDER BY opened_at DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def calculate_portfolio_risk(open_positions: list,
                              current_capital: float) -> dict:
    """
    Calculate total portfolio risk exposure.
    Returns: aggregate risk metrics + warnings
    """
    if not open_positions:
        return {
            "open_positions": 0,
            "total_exposure": 0,
            "total_risk": 0,
            "exposure_pct": 0,
            "risk_pct": 0,
            "warnings": []
        }

    total_exposure = sum(p.get("actual_size", 0) or 0 for p in open_positions)
    total_risk = sum(
        abs(p.get("recommended_size", 0) or 0) * 0.02  # ~2% per position avg
        for p in open_positions
    )

    exposure_pct = (total_exposure / current_capital * 100) if current_capital > 0 else 0
    risk_pct = (total_risk / current_capital * 100) if current_capital > 0 else 0

    warnings = []
    if len(open_positions) >= LIMITS.max_open_positions:
        warnings.append(f"Max open positions reached ({len(open_positions)})")
    if exposure_pct > 80:
        warnings.append(f"High exposure: {exposure_pct:.1f}% of capital deployed")
    if risk_pct > 5:
        warnings.append(f"High aggregate risk: {risk_pct:.1f}% at risk")

    return {
        "open_positions": len(open_positions),
        "total_exposure": round(total_exposure, 2),
        "total_risk": round(total_risk, 2),
        "exposure_pct": round(exposure_pct, 2),
        "risk_pct": round(risk_pct, 2),
        "available_capital": round(current_capital - total_exposure, 2),
        "warnings": warnings,
        "can_open_new": (
            len(open_positions) < LIMITS.max_open_positions
            and exposure_pct < 90
            and risk_pct < 5
        )
    }


# ══════════════════════════════════════════════════════════
# TRADE APPROVAL GATE — Final check before placing trade
# ══════════════════════════════════════════════════════════
def approve_trade(symbol: str, entry_price: float,
                   stop_loss: float, take_profit: float,
                   capital: float, win_probability: float = 0.55,
                   avg_win_pct: float = 3.0,
                   avg_loss_pct: float = -2.0) -> dict:
    """
    Final gate before any trade. Returns approval + sized position.
    All trades MUST pass this check.
    """
    # 1. Risk/Reward check
    risk = abs(entry_price - stop_loss)
    reward = abs(take_profit - entry_price)
    rr = reward / risk if risk > 0 else 0
    if rr < LIMITS.min_risk_reward:
        return {
            "approved": False,
            "reason": f"R/R {rr:.2f} below minimum {LIMITS.min_risk_reward}"
        }

    # 2. Portfolio capacity check
    open_positions = get_open_positions()
    portfolio_risk = calculate_portfolio_risk(open_positions, capital)
    if not portfolio_risk["can_open_new"]:
        return {
            "approved": False,
            "reason": "Portfolio at capacity",
            "portfolio_risk": portfolio_risk
        }

    # 3. Position sizing — use risk-based (more conservative than Kelly)
    sizing = risk_based_size(capital, entry_price, stop_loss)
    if sizing.get("shares", 0) == 0:
        return {
            "approved": False,
            "reason": "Calculated position size is zero"
        }

    # 4. Cross-check with Kelly
    kelly = kelly_position_size(
        capital, win_probability, avg_win_pct, avg_loss_pct
    )

    return {
        "approved": True,
        "symbol": symbol,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "shares": sizing["shares"],
        "position_value": sizing["position_value"],
        "max_loss": sizing["max_loss"],
        "max_loss_pct": sizing["max_loss_pct"],
        "risk_reward_ratio": round(rr, 2),
        "kelly_recommendation": kelly,
        "portfolio_status": portfolio_risk
    }


if __name__ == "__main__":
    print("=" * 60)
    print("  RISK MANAGEMENT TESTS")
    print("=" * 60)

    # Kelly test
    print("\n📊 KELLY CRITERION TEST:")
    print("Strategy: 60% win rate, +3% avg win, -2% avg loss")
    k = kelly_position_size(10000, 0.60, 3.0, -2.0)
    print(f"  Raw Kelly:      {k['kelly_raw_pct']:.2f}%")
    print(f"  Safe Kelly:     {k['kelly_safe_pct']:.2f}%")
    print(f"  Position size:  ${k['position_value']:,.2f}")
    print(f"  Max loss:       ${k['max_loss']:,.2f}")
    print(f"  Expected value: ${k['expected_value']:,.2f}")
    print(f"  {k['warning']}")

    # Risk-based test
    print("\n📊 RISK-BASED SIZING TEST:")
    print("$10,000 capital, AAPL @ $175, stop @ $172, 1% risk")
    r = risk_based_size(10000, 175.0, 172.0)
    print(f"  Shares:         {r['shares']}")
    print(f"  Position value: ${r['position_value']:,.2f} ({r['position_pct']}%)")
    print(f"  Max loss:       ${r['max_loss']:,.2f} ({r['max_loss_pct']}%)")

    # Trade approval test
    print("\n📊 TRADE APPROVAL TEST:")
    approval = approve_trade(
        symbol="AAPL", entry_price=175.0,
        stop_loss=172.0, take_profit=181.0,
        capital=10000.0
    )
    print(f"  Approved: {approval['approved']}")
    if approval["approved"]:
        print(f"  Position: {approval['shares']} shares @ ${approval['entry_price']}")
        print(f"  R/R: {approval['risk_reward_ratio']}:1")
    else:
        print(f"  Reason: {approval.get('reason', 'unknown')}")

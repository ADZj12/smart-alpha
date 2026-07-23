"""
smart-alpha/core/validation/validator.py
Strategy Validator — 3-Phase Validation System
Ensures paper trading profits transfer to live trading

Phase 1: Backtest (historical proof)
Phase 2: Paper Trading (live conditions, fake money)
Phase 3: Tiny Live (small real capital)

Only strategies passing all 3 phases get full capital allocation.
"""

import logging
import statistics
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════
# VALIDATION CRITERIA
# ══════════════════════════════════════════════════════════
@dataclass
class ValidationCriteria:
    """Strict criteria a strategy must meet to be approved."""

    # Phase 1: Backtest minimums
    min_sharpe_backtest: float = 1.5
    max_drawdown_backtest: float = 10.0
    min_win_rate_backtest: float = 50.0
    min_profit_factor_backtest: float = 1.5
    min_trades_backtest: int = 30  # Statistical significance

    # Phase 2: Paper trading minimums
    min_paper_trading_days: int = 30
    min_paper_trades: int = 20
    max_backtest_paper_divergence: float = 30.0  # % difference allowed

    # Phase 3: Live trading minimums
    min_live_trading_days: int = 30
    min_live_trades: int = 15
    starting_capital_pct: float = 10.0  # Start with 10% of full capital


CRITERIA = ValidationCriteria()


# ══════════════════════════════════════════════════════════
# PHASE 1: BACKTEST VALIDATION
# ══════════════════════════════════════════════════════════
def validate_backtest(backtest_result: dict) -> dict:
    """
    Phase 1: Check if strategy passes backtest validation.
    backtest_result: output from engine.backtest_strategy()
    """
    failures = []

    if backtest_result.get("sharpe_ratio", 0) < CRITERIA.min_sharpe_backtest:
        failures.append(
            f"Sharpe {backtest_result.get('sharpe_ratio', 0):.2f} < "
            f"{CRITERIA.min_sharpe_backtest}"
        )
    if backtest_result.get("max_drawdown_pct", 100) > CRITERIA.max_drawdown_backtest:
        failures.append(
            f"Max DD {backtest_result.get('max_drawdown_pct', 0):.2f}% > "
            f"{CRITERIA.max_drawdown_backtest}%"
        )
    if backtest_result.get("win_rate", 0) < CRITERIA.min_win_rate_backtest:
        failures.append(
            f"Win rate {backtest_result.get('win_rate', 0):.1f}% < "
            f"{CRITERIA.min_win_rate_backtest}%"
        )
    if backtest_result.get("profit_factor", 0) < CRITERIA.min_profit_factor_backtest:
        failures.append(
            f"Profit factor {backtest_result.get('profit_factor', 0):.2f} < "
            f"{CRITERIA.min_profit_factor_backtest}"
        )
    if backtest_result.get("total_trades", 0) < CRITERIA.min_trades_backtest:
        failures.append(
            f"Only {backtest_result.get('total_trades', 0)} trades — "
            f"need {CRITERIA.min_trades_backtest}+ for significance"
        )

    passed = len(failures) == 0
    return {
        "phase": "backtest",
        "passed": passed,
        "failures": failures,
        "metrics": backtest_result,
        "verdict": "✅ APPROVED for paper trading" if passed
                   else "❌ REJECTED — improve strategy first",
        "next_step": "Move to paper trading for 30+ days" if passed
                     else "Optimize strategy or pick a different one",
        "validated_at": datetime.utcnow().isoformat()
    }


# ══════════════════════════════════════════════════════════
# PHASE 2: PAPER TRADING VALIDATION
# ══════════════════════════════════════════════════════════
def validate_paper_trading(strategy_name: str,
                            backtest_metrics: dict) -> dict:
    """
    Phase 2: Check if paper trading matches backtest expectations.
    Pulls actual paper trades from database and compares.
    """
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM paper_trades
        WHERE strategy = ?
          AND closed_at IS NOT NULL
          AND opened_at >= datetime('now', ?)
        ORDER BY opened_at
    """, (strategy_name, f'-{CRITERIA.min_paper_trading_days} days')).fetchall()
    conn.close()
    paper_trades = [dict(r) for r in rows]

    failures = []
    metrics = {}

    if len(paper_trades) < CRITERIA.min_paper_trades:
        failures.append(
            f"Only {len(paper_trades)} paper trades — "
            f"need {CRITERIA.min_paper_trades}+"
        )
        return {
            "phase": "paper_trading",
            "passed": False,
            "failures": failures,
            "verdict": "⏳ NOT ENOUGH DATA — keep paper trading",
            "next_step": f"Run {CRITERIA.min_paper_trades - len(paper_trades)} more paper trades"
        }

    # Calculate paper trading metrics
    pnls = [t.get("pnl", 0) for t in paper_trades if t.get("pnl") is not None]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]

    paper_win_rate = (len(wins) / len(pnls) * 100) if pnls else 0
    paper_avg_win = statistics.mean(wins) if wins else 0
    paper_avg_loss = statistics.mean(losses) if losses else 0
    paper_total_pnl = sum(pnls)
    paper_total_wins = sum(wins)
    paper_total_losses = abs(sum(losses)) or 1
    paper_profit_factor = paper_total_wins / paper_total_losses

    metrics = {
        "trades": len(paper_trades),
        "win_rate": round(paper_win_rate, 1),
        "avg_win": round(paper_avg_win, 2),
        "avg_loss": round(paper_avg_loss, 2),
        "total_pnl": round(paper_total_pnl, 2),
        "profit_factor": round(paper_profit_factor, 2)
    }

    # Compare to backtest
    backtest_wr = backtest_metrics.get("win_rate", 0)
    bt_pf = backtest_metrics.get("profit_factor", 0)

    if abs(paper_win_rate - backtest_wr) / max(backtest_wr, 1) * 100 > \
            CRITERIA.max_backtest_paper_divergence:
        failures.append(
            f"Win rate divergence: paper {paper_win_rate:.1f}% vs "
            f"backtest {backtest_wr:.1f}% (>30% off)"
        )
    if abs(paper_profit_factor - bt_pf) / max(bt_pf, 0.1) * 100 > \
            CRITERIA.max_backtest_paper_divergence:
        failures.append(
            f"Profit factor divergence: paper {paper_profit_factor:.2f} vs "
            f"backtest {bt_pf:.2f}"
        )
    if paper_total_pnl <= 0:
        failures.append(f"Negative paper P&L: ${paper_total_pnl:.2f}")
    if paper_profit_factor < 1.2:  # Slightly relaxed from backtest
        failures.append(f"Paper profit factor too low: {paper_profit_factor:.2f}")

    passed = len(failures) == 0
    return {
        "phase": "paper_trading",
        "passed": passed,
        "failures": failures,
        "metrics": metrics,
        "backtest_metrics": backtest_metrics,
        "verdict": "✅ APPROVED for tiny live trading" if passed
                   else "❌ REJECTED — paper results don't match backtest",
        "next_step": (f"Start tiny live trading with "
                      f"{CRITERIA.starting_capital_pct}% of capital"
                      if passed else
                      "Investigate why paper trading underperforms backtest"),
        "validated_at": datetime.utcnow().isoformat()
    }


# ══════════════════════════════════════════════════════════
# PHASE 3: LIVE TRADING VALIDATION
# ══════════════════════════════════════════════════════════
def validate_live_trading(strategy_name: str,
                            paper_metrics: dict) -> dict:
    """
    Phase 3: Check if tiny live trading proves strategy works with real money.
    """
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM trade_log
        WHERE signal_source = ?
          AND status = 'closed'
          AND opened_at >= datetime('now', ?)
        ORDER BY opened_at
    """, (strategy_name, f'-{CRITERIA.min_live_trading_days} days')).fetchall()
    conn.close()
    live_trades = [dict(r) for r in rows]

    failures = []

    if len(live_trades) < CRITERIA.min_live_trades:
        failures.append(
            f"Only {len(live_trades)} live trades — "
            f"need {CRITERIA.min_live_trades}+"
        )
        return {
            "phase": "live_trading",
            "passed": False,
            "failures": failures,
            "verdict": "⏳ KEEP TINY LIVE TRADING",
            "next_step": f"Need {CRITERIA.min_live_trades - len(live_trades)} more live trades"
        }

    pnls = [t.get("pnl", 0) for t in live_trades if t.get("pnl") is not None]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    live_win_rate = (len(wins) / len(pnls) * 100) if pnls else 0
    live_total_pnl = sum(pnls)

    # Live should match paper trading within 30%
    paper_wr = paper_metrics.get("win_rate", 0)
    if abs(live_win_rate - paper_wr) / max(paper_wr, 1) * 100 > 30:
        failures.append(
            f"Live win rate {live_win_rate:.1f}% diverges from "
            f"paper {paper_wr:.1f}%"
        )
    if live_total_pnl <= 0:
        failures.append(f"Live P&L negative: ${live_total_pnl:.2f}")

    passed = len(failures) == 0
    return {
        "phase": "live_trading",
        "passed": passed,
        "failures": failures,
        "metrics": {
            "trades": len(live_trades),
            "win_rate": round(live_win_rate, 1),
            "total_pnl": round(live_total_pnl, 2)
        },
        "verdict": "🚀 APPROVED FOR FULL CAPITAL" if passed
                   else "❌ Live trading underperforms — investigate",
        "next_step": "Scale to full capital allocation" if passed
                     else "Pause and review",
        "validated_at": datetime.utcnow().isoformat()
    }


# ══════════════════════════════════════════════════════════
# FULL 3-PHASE VALIDATION
# ══════════════════════════════════════════════════════════
def validate_strategy_full(strategy_name: str,
                            backtest_result: dict) -> dict:
    """
    Run all 3 validation phases on a strategy.
    Returns full validation report with current phase and next steps.
    """
    print(f"\n🔬 VALIDATING STRATEGY: {strategy_name}")
    print("=" * 60)

    # Phase 1
    p1 = validate_backtest(backtest_result)
    print(f"\nPhase 1 — BACKTEST: {p1['verdict']}")
    if p1["failures"]:
        for f in p1["failures"]:
            print(f"   ❌ {f}")

    if not p1["passed"]:
        return {
            "strategy": strategy_name,
            "current_phase": "phase_1_failed",
            "phase_1": p1,
            "phase_2": None,
            "phase_3": None,
            "approved_for_live": False,
            "summary": p1["verdict"],
            "next_step": p1["next_step"]
        }

    # Phase 2
    p2 = validate_paper_trading(strategy_name, backtest_result)
    print(f"\nPhase 2 — PAPER TRADING: {p2['verdict']}")
    if p2["failures"]:
        for f in p2["failures"]:
            print(f"   ❌ {f}")

    if not p2["passed"]:
        return {
            "strategy": strategy_name,
            "current_phase": "phase_2_in_progress",
            "phase_1": p1,
            "phase_2": p2,
            "phase_3": None,
            "approved_for_live": False,
            "summary": p2["verdict"],
            "next_step": p2["next_step"]
        }

    # Phase 3
    p3 = validate_live_trading(strategy_name, p2["metrics"])
    print(f"\nPhase 3 — LIVE TRADING: {p3['verdict']}")
    if p3["failures"]:
        for f in p3["failures"]:
            print(f"   ❌ {f}")

    return {
        "strategy": strategy_name,
        "current_phase": ("approved" if p3["passed"]
                          else "phase_3_in_progress"),
        "phase_1": p1,
        "phase_2": p2,
        "phase_3": p3,
        "approved_for_live": p3["passed"],
        "summary": p3["verdict"],
        "next_step": p3["next_step"]
    }


# ══════════════════════════════════════════════════════════
# CONTINUOUS MONITORING — Detect strategy degradation
# ══════════════════════════════════════════════════════════
def monitor_strategy_health(strategy_name: str,
                              lookback_days: int = 30) -> dict:
    """
    Check if a live strategy is degrading.
    Warns if signs of breakdown appear.
    """
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM trade_log
        WHERE signal_source = ?
          AND status = 'closed'
          AND opened_at >= datetime('now', ?)
        ORDER BY opened_at
    """, (strategy_name, f'-{lookback_days} days')).fetchall()
    conn.close()
    trades = [dict(r) for r in rows]

    if len(trades) < 5:
        return {"status": "insufficient_data"}

    pnls = [t.get("pnl", 0) for t in trades]
    recent = pnls[-10:] if len(pnls) >= 10 else pnls
    older = pnls[:-10] if len(pnls) >= 20 else []

    warnings = []

    # Recent losing streak
    consecutive_losses = 0
    for p in reversed(pnls):
        if p <= 0:
            consecutive_losses += 1
        else:
            break
    if consecutive_losses >= 5:
        warnings.append(f"🚨 {consecutive_losses} consecutive losses")

    # Recent vs older performance
    if older and recent:
        recent_avg = statistics.mean(recent)
        older_avg = statistics.mean(older)
        if recent_avg < older_avg * 0.5:
            warnings.append(
                f"🚨 Recent performance 50%+ worse: "
                f"${recent_avg:.2f} vs ${older_avg:.2f}"
            )

    # Drawdown check
    cumulative = []
    running = 0
    for p in pnls:
        running += p
        cumulative.append(running)
    if cumulative:
        peak = max(cumulative)
        current = cumulative[-1]
        drawdown_pct = (
            (peak - current) / abs(peak) * 100
            if peak != 0 else 0
        )
        if drawdown_pct > 8:
            warnings.append(f"🚨 Drawdown {drawdown_pct:.1f}% from peak")

    win_rate = (len([p for p in pnls if p > 0]) / len(pnls) * 100) if pnls else 0
    if win_rate < 40:
        warnings.append(f"🚨 Win rate dropped to {win_rate:.1f}%")

    health_status = (
        "❌ DEGRADING — review immediately" if warnings
        else "✅ HEALTHY"
    )

    if warnings:
        log_audit(
            "strategy_degradation", "validator",
            f"{strategy_name}: {', '.join(warnings)}"
        )

    return {
        "strategy": strategy_name,
        "status": health_status,
        "warnings": warnings,
        "recent_trades": len(trades),
        "win_rate": round(win_rate, 1),
        "total_pnl": round(sum(pnls), 2),
        "checked_at": datetime.utcnow().isoformat()
    }


# ══════════════════════════════════════════════════════════
# MARKET REGIME DETECTION
# ══════════════════════════════════════════════════════════
def detect_market_regime(spy_candles: list = None) -> dict:
    """
    Identify current market regime — strategies work differently in each.
    Pull SPY data and analyze:
    - Trend (bull/bear/sideways)
    - Volatility (high/normal/low)
    - Crisis mode (everything correlated)
    """
    from core.stocks.data_layer import get_historical, sma, atr

    if spy_candles is None:
        spy_candles = get_historical("SPY", "6mo", "1d")

    if len(spy_candles) < 50:
        return {"regime": "unknown", "reason": "insufficient_data"}

    closes = [c["close"] for c in spy_candles]
    highs = [c["high"] for c in spy_candles]
    lows = [c["low"] for c in spy_candles]
    current_price = closes[-1]

    sma_20 = sma(closes, 20)
    sma_50 = sma(closes, 50)
    atr_values = atr(highs, lows, closes, 14)

    # Trend
    if sma_20 and sma_50:
        if current_price > sma_50[-1] * 1.02 and sma_20[-1] > sma_50[-1]:
            trend = "bull"
        elif current_price < sma_50[-1] * 0.98 and sma_20[-1] < sma_50[-1]:
            trend = "bear"
        else:
            trend = "sideways"
    else:
        trend = "unknown"

    # Volatility
    if atr_values:
        avg_atr = statistics.mean(atr_values[-30:])
        recent_atr = atr_values[-1]
        atr_ratio = recent_atr / avg_atr if avg_atr > 0 else 1
        if atr_ratio > 1.5:
            volatility = "high"
        elif atr_ratio < 0.7:
            volatility = "low"
        else:
            volatility = "normal"
    else:
        volatility = "unknown"

    regime = f"{trend}_{volatility}_volatility"

    # Strategy recommendations per regime
    recommendations = {
        "bull_low_volatility": "Trend following + breakout strategies thrive",
        "bull_normal_volatility": "Momentum strategies work well",
        "bull_high_volatility": "Be cautious — trend may be ending",
        "sideways_normal_volatility": "Mean reversion is best",
        "sideways_low_volatility": "Range trading, avoid breakouts",
        "sideways_high_volatility": "DANGEROUS — wait for clarity",
        "bear_high_volatility": "Defensive — short or sit out",
        "bear_normal_volatility": "Selective long on quality dips",
        "bear_low_volatility": "Watch for trend reversal",
    }

    return {
        "regime": regime,
        "trend": trend,
        "volatility": volatility,
        "spy_price": current_price,
        "spy_50_sma": round(sma_50[-1], 2) if sma_50 else None,
        "recommendation": recommendations.get(regime, "Stay cautious"),
        "detected_at": datetime.utcnow().isoformat()
    }


if __name__ == "__main__":
    print("=" * 60)
    print("  STRATEGY VALIDATION SYSTEM")
    print("=" * 60)
    print("\nThis ensures paper trading profits transfer to live trading.\n")

    print("3-Phase Validation:")
    print("  Phase 1 — Backtest (historical proof)")
    print(f"    ✓ Sharpe > {CRITERIA.min_sharpe_backtest}")
    print(f"    ✓ Max DD < {CRITERIA.max_drawdown_backtest}%")
    print(f"    ✓ Win Rate > {CRITERIA.min_win_rate_backtest}%")
    print(f"    ✓ Profit Factor > {CRITERIA.min_profit_factor_backtest}")
    print(f"    ✓ Min {CRITERIA.min_trades_backtest} trades")

    print(f"\n  Phase 2 — Paper Trading ({CRITERIA.min_paper_trading_days}+ days)")
    print(f"    ✓ Min {CRITERIA.min_paper_trades} trades")
    print(f"    ✓ Match backtest within {CRITERIA.max_backtest_paper_divergence}%")
    print(f"    ✓ Positive P&L")

    print(f"\n  Phase 3 — Tiny Live ({CRITERIA.min_live_trading_days}+ days)")
    print(f"    ✓ Start with {CRITERIA.starting_capital_pct}% of capital")
    print(f"    ✓ Min {CRITERIA.min_live_trades} trades")
    print(f"    ✓ Match paper trading performance")

    print("\n" + "=" * 60)
    print("Detecting current market regime...")
    regime = detect_market_regime()
    print(f"\nMarket Regime: {regime.get('regime', 'unknown')}")
    print(f"Recommendation: {regime.get('recommendation', 'wait')}")

"""
smart-alpha/core/validation/paper_trader.py
Paper Trading Engine — Identical to live trading but with fake money
Tracks every signal, applies REAL costs, validates results

The key principle: paper trading must be IDENTICAL to live trading
- Same signals
- Same execution timing
- Same costs (commission, spread, slippage)
- Same risk management
- Same data sources
"""

import logging
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR, STARTING_CAPITAL
from core.database.db import get_connection, log_audit
from core.stocks.data_layer import COSTS

logger = logging.getLogger(__name__)


def init_paper_trading_table():
    """Create paper_trades table if it doesn't exist."""
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            strategy TEXT NOT NULL,
            symbol TEXT NOT NULL,
            asset_type TEXT,
            action TEXT,
            entry_price REAL,
            exit_price REAL,
            shares INTEGER,
            stop_loss REAL,
            take_profit REAL,
            entry_costs REAL DEFAULT 0,
            exit_costs REAL DEFAULT 0,
            gross_pnl REAL DEFAULT 0,
            pnl REAL DEFAULT 0,
            return_pct REAL DEFAULT 0,
            status TEXT DEFAULT 'open',
            exit_reason TEXT,
            opened_at TEXT DEFAULT CURRENT_TIMESTAMP,
            closed_at TEXT,
            holding_days INTEGER DEFAULT 0
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS paper_portfolio (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capital REAL,
            equity REAL,
            open_positions INTEGER DEFAULT 0,
            total_pnl REAL DEFAULT 0,
            daily_pnl REAL DEFAULT 0,
            peak_equity REAL,
            current_drawdown_pct REAL DEFAULT 0,
            max_drawdown_pct REAL DEFAULT 0,
            snapshot_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


# ══════════════════════════════════════════════════════════
# OPEN A PAPER TRADE
# ══════════════════════════════════════════════════════════
def open_paper_trade(strategy: str, symbol: str, action: str,
                       entry_price: float, shares: int,
                       stop_loss: float, take_profit: float,
                       asset_type: str = "stock") -> int:
    """
    Open a paper trade with REAL costs applied.
    Returns trade ID.
    """
    init_paper_trading_table()

    # Apply REAL entry costs
    entry_cost_data = COSTS.total_cost_per_trade(
        symbol, entry_price, shares, "market"
    )
    entry_cost = entry_cost_data["total_cost"]

    # Apply realistic slippage (entry price worsens slightly)
    actual_entry = entry_price * (1 + COSTS.slippage_market)

    conn = get_connection()
    cursor = conn.execute("""
        INSERT INTO paper_trades
            (strategy, symbol, asset_type, action, entry_price,
             shares, stop_loss, take_profit, entry_costs, status, opened_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', CURRENT_TIMESTAMP)
    """, (
        strategy, symbol, asset_type, action,
        actual_entry, shares, stop_loss, take_profit,
        entry_cost
    ))
    trade_id = cursor.lastrowid
    conn.commit()
    conn.close()

    log_audit(
        "paper_trade_opened", "paper_trader",
        f"{strategy}: {action} {shares} {symbol} @ ${actual_entry:.2f}"
    )

    print(f"\n📝 PAPER TRADE OPENED")
    print(f"   ID: {trade_id}")
    print(f"   Strategy: {strategy}")
    print(f"   {action} {shares} {symbol} @ ${actual_entry:.2f}")
    print(f"   Stop: ${stop_loss} | Target: ${take_profit}")
    print(f"   Entry costs: ${entry_cost:.2f} (commission + spread + slippage)")

    return trade_id


# ══════════════════════════════════════════════════════════
# CLOSE A PAPER TRADE
# ══════════════════════════════════════════════════════════
def close_paper_trade(trade_id: int, exit_price: float,
                        exit_reason: str = "manual") -> dict:
    """
    Close a paper trade and calculate REALISTIC P&L.
    exit_reason: 'target', 'stop', 'manual', 'timeout'
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM paper_trades WHERE id = ?", (trade_id,)
    ).fetchone()
    if not row:
        conn.close()
        return {"error": "Trade not found"}

    trade = dict(row)
    if trade["status"] != "open":
        conn.close()
        return {"error": "Trade already closed"}

    # Apply REAL exit costs + slippage
    actual_exit = exit_price * (1 - COSTS.slippage_market)
    exit_cost_data = COSTS.total_cost_per_trade(
        trade["symbol"], actual_exit, trade["shares"], "market"
    )
    exit_cost = exit_cost_data["total_cost"]

    # Calculate P&L
    gross_pnl = (actual_exit - trade["entry_price"]) * trade["shares"]
    if trade["action"].lower() == "sell":
        gross_pnl = -gross_pnl

    total_costs = trade["entry_costs"] + exit_cost
    net_pnl = gross_pnl - total_costs
    return_pct = (net_pnl / (trade["entry_price"] * trade["shares"])) * 100

    # Calculate holding days
    opened = datetime.fromisoformat(trade["opened_at"].replace(" ", "T"))
    holding_days = (datetime.utcnow() - opened).days

    conn.execute("""
        UPDATE paper_trades
        SET exit_price = ?,
            exit_costs = ?,
            gross_pnl = ?,
            pnl = ?,
            return_pct = ?,
            status = 'closed',
            exit_reason = ?,
            closed_at = CURRENT_TIMESTAMP,
            holding_days = ?
        WHERE id = ?
    """, (
        actual_exit, exit_cost, round(gross_pnl, 2),
        round(net_pnl, 2), round(return_pct, 2),
        exit_reason, holding_days, trade_id
    ))
    conn.commit()
    conn.close()

    result = {
        "trade_id": trade_id,
        "symbol": trade["symbol"],
        "strategy": trade["strategy"],
        "entry_price": trade["entry_price"],
        "exit_price": actual_exit,
        "shares": trade["shares"],
        "gross_pnl": round(gross_pnl, 2),
        "total_costs": round(total_costs, 2),
        "net_pnl": round(net_pnl, 2),
        "return_pct": round(return_pct, 2),
        "exit_reason": exit_reason,
        "holding_days": holding_days
    }

    print(f"\n📝 PAPER TRADE CLOSED")
    print(f"   {trade['symbol']} ({trade['strategy']})")
    print(f"   Entry: ${trade['entry_price']:.2f} → Exit: ${actual_exit:.2f}")
    print(f"   Gross P&L: ${gross_pnl:+.2f}")
    print(f"   Costs:     ${total_costs:.2f}")
    print(f"   NET P&L:   ${net_pnl:+.2f} ({return_pct:+.2f}%)")
    print(f"   Reason:    {exit_reason} | Held: {holding_days}d")

    log_audit(
        "paper_trade_closed", "paper_trader",
        f"{trade['symbol']}: {return_pct:+.2f}% (${net_pnl:+.2f})"
    )

    return result


# ══════════════════════════════════════════════════════════
# CHECK ALL OPEN PAPER TRADES — Run periodically
# ══════════════════════════════════════════════════════════
def check_open_trades(price_lookup: dict = None) -> list:
    """
    Check open paper trades against current prices.
    Auto-close if stop loss or take profit hit.
    price_lookup: {symbol: current_price} — if None, fetches live
    """
    from core.stocks.data_layer import get_price

    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM paper_trades WHERE status = 'open'"
    ).fetchall()
    open_trades = [dict(r) for r in rows]
    conn.close()

    closed = []
    for trade in open_trades:
        symbol = trade["symbol"]
        if price_lookup and symbol in price_lookup:
            current_price = price_lookup[symbol]
        else:
            current_price = get_price(symbol)
        if not current_price:
            continue

        action = trade["action"].lower()
        stop_loss = trade["stop_loss"]
        take_profit = trade["take_profit"]

        if action == "buy":
            if current_price <= stop_loss:
                closed.append(close_paper_trade(
                    trade["id"], stop_loss, "stop"))
            elif current_price >= take_profit:
                closed.append(close_paper_trade(
                    trade["id"], take_profit, "target"))
        else:  # sell/short
            if current_price >= stop_loss:
                closed.append(close_paper_trade(
                    trade["id"], stop_loss, "stop"))
            elif current_price <= take_profit:
                closed.append(close_paper_trade(
                    trade["id"], take_profit, "target"))

    return closed


# ══════════════════════════════════════════════════════════
# DAILY PORTFOLIO SNAPSHOT
# ══════════════════════════════════════════════════════════
def take_portfolio_snapshot(starting_capital: float = None) -> dict:
    """Take a daily snapshot of paper portfolio performance."""
    starting_capital = starting_capital or STARTING_CAPITAL
    init_paper_trading_table()
    conn = get_connection()

    # Calculate metrics
    closed = conn.execute(
        "SELECT * FROM paper_trades WHERE status = 'closed'"
    ).fetchall()
    open_trades = conn.execute(
        "SELECT COUNT(*) as cnt FROM paper_trades WHERE status = 'open'"
    ).fetchone()

    total_pnl = sum(t["pnl"] or 0 for t in closed)
    current_equity = starting_capital + total_pnl

    # Get yesterday's equity
    last_snapshot = conn.execute("""
        SELECT * FROM paper_portfolio
        ORDER BY snapshot_at DESC LIMIT 1
    """).fetchone()
    yesterday_equity = (last_snapshot["equity"]
                         if last_snapshot else starting_capital)
    daily_pnl = current_equity - yesterday_equity

    # Drawdown calc
    peak = max(
        (s["peak_equity"] for s in conn.execute(
            "SELECT peak_equity FROM paper_portfolio").fetchall()),
        default=starting_capital
    )
    if current_equity > peak:
        peak = current_equity
    drawdown_pct = (
        ((peak - current_equity) / peak) * 100 if peak > 0 else 0
    )
    max_drawdown_pct = max(
        drawdown_pct,
        last_snapshot["max_drawdown_pct"] if last_snapshot else 0
    )

    conn.execute("""
        INSERT INTO paper_portfolio
            (capital, equity, open_positions, total_pnl, daily_pnl,
             peak_equity, current_drawdown_pct, max_drawdown_pct)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        starting_capital, current_equity, open_trades["cnt"],
        total_pnl, daily_pnl, peak,
        round(drawdown_pct, 2), round(max_drawdown_pct, 2)
    ))
    conn.commit()
    conn.close()

    snapshot = {
        "date": datetime.utcnow().date().isoformat(),
        "starting_capital": starting_capital,
        "current_equity": round(current_equity, 2),
        "total_pnl": round(total_pnl, 2),
        "total_return_pct": round(
            (total_pnl / starting_capital) * 100, 2),
        "daily_pnl": round(daily_pnl, 2),
        "open_positions": open_trades["cnt"],
        "closed_trades": len(closed),
        "peak_equity": round(peak, 2),
        "current_drawdown_pct": round(drawdown_pct, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2)
    }

    print(f"\n📊 PORTFOLIO SNAPSHOT")
    print(f"   Equity:       ${snapshot['current_equity']:,.2f}")
    print(f"   Total P&L:    ${snapshot['total_pnl']:+.2f} "
          f"({snapshot['total_return_pct']:+.2f}%)")
    print(f"   Daily P&L:    ${snapshot['daily_pnl']:+.2f}")
    print(f"   Drawdown:     {snapshot['current_drawdown_pct']:.2f}% "
          f"(max: {snapshot['max_drawdown_pct']:.2f}%)")
    print(f"   Open: {snapshot['open_positions']} | "
          f"Closed: {snapshot['closed_trades']}")

    return snapshot


# ══════════════════════════════════════════════════════════
# PERFORMANCE REPORT
# ══════════════════════════════════════════════════════════
def get_strategy_performance(strategy: str = None,
                                days: int = 30) -> dict:
    """Get detailed performance metrics for paper trading."""
    conn = get_connection()
    query = """
        SELECT * FROM paper_trades
        WHERE status = 'closed'
          AND closed_at >= datetime('now', ?)
    """
    params = [f'-{days} days']
    if strategy:
        query += " AND strategy = ?"
        params.append(strategy)

    rows = conn.execute(query, params).fetchall()
    conn.close()
    trades = [dict(r) for r in rows]

    if not trades:
        return {"trades": 0, "message": "No closed trades found"}

    pnls = [t["pnl"] for t in trades if t["pnl"] is not None]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]

    total_pnl = sum(pnls)
    total_costs = sum(
        (t["entry_costs"] or 0) + (t["exit_costs"] or 0) for t in trades
    )

    return {
        "strategy": strategy or "all",
        "period_days": days,
        "total_trades": len(trades),
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate": round(len(wins) / len(trades) * 100, 1) if trades else 0,
        "total_pnl": round(total_pnl, 2),
        "total_costs_paid": round(total_costs, 2),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0,
        "profit_factor": round(
            sum(wins) / abs(sum(losses)), 2) if losses else 0,
        "avg_holding_days": round(
            sum(t["holding_days"] or 0 for t in trades) / len(trades), 1)
    }


if __name__ == "__main__":
    init_paper_trading_table()
    print("=" * 60)
    print("  PAPER TRADING ENGINE")
    print("=" * 60)
    print("\nReady to track every signal with REAL costs applied.")
    print("\nUsage:")
    print("  open_paper_trade(strategy, symbol, 'buy', entry, shares, sl, tp)")
    print("  close_paper_trade(trade_id, exit_price, 'target')")
    print("  check_open_trades()  ← run regularly")
    print("  take_portfolio_snapshot()  ← run daily")
    print("  get_strategy_performance()  ← review results")
    perf = get_strategy_performance(days=30)
    print(f"\nLast 30 days: {perf}")

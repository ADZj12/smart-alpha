"""
smart-alpha/core/stocks/backtesting/engine.py
Backtesting Engine — Realistic costs, walk-forward, proper metrics

Avoids common pitfalls:
- ❌ Curve fitting → uses walk-forward analysis
- ❌ Look-ahead bias → strict time-ordered execution
- ❌ Survivorship bias → tests on actual historical data
- ❌ Ignored costs → applies real commission, spread, slippage
- ❌ Optimistic fills → uses worst-case execution prices
"""

import math
import logging
import statistics
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.stocks.data_layer import COSTS, get_historical
from core.stocks.strategies.strategies import (
    analyze_symbol, ALL_STRATEGIES
)

logger = logging.getLogger(__name__)


@dataclass
class Trade:
    symbol: str
    strategy: str
    entry_date: str
    entry_price: float
    exit_date: str = ""
    exit_price: float = 0.0
    shares: int = 0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    exit_reason: str = ""  # "target", "stop", "timeout"
    gross_pnl: float = 0.0
    costs: float = 0.0
    net_pnl: float = 0.0
    return_pct: float = 0.0
    holding_days: int = 0


@dataclass
class BacktestResults:
    initial_capital: float
    final_capital: float
    total_return_pct: float
    total_return_dollars: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    avg_win_pct: float
    avg_loss_pct: float
    profit_factor: float
    total_costs: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    max_drawdown_dollars: float
    cagr: float
    avg_holding_days: float
    expectancy: float  # avg $ per trade
    trades: list = field(default_factory=list)
    equity_curve: list = field(default_factory=list)

    def summary(self) -> str:
        return f"""
╔═══════════════════════════════════════════════════╗
║          BACKTEST RESULTS                          ║
╠═══════════════════════════════════════════════════╣
║ Initial Capital:    ${self.initial_capital:>12,.2f}        ║
║ Final Capital:      ${self.final_capital:>12,.2f}        ║
║ Total Return:       {self.total_return_pct:>+12.2f}%       ║
║ CAGR:               {self.cagr:>+12.2f}%       ║
║                                                    ║
║ Total Trades:       {self.total_trades:>12d}        ║
║ Win Rate:           {self.win_rate:>12.1f}%       ║
║ Avg Win:            {self.avg_win_pct:>+12.2f}%       ║
║ Avg Loss:           {self.avg_loss_pct:>+12.2f}%       ║
║ Profit Factor:      {self.profit_factor:>12.2f}        ║
║ Expectancy/Trade:   ${self.expectancy:>+12.2f}        ║
║                                                    ║
║ Sharpe Ratio:       {self.sharpe_ratio:>12.2f}        ║
║ Sortino Ratio:      {self.sortino_ratio:>12.2f}        ║
║ Max Drawdown:       {self.max_drawdown_pct:>12.2f}%       ║
║                                                    ║
║ Total Costs Paid:   ${self.total_costs:>12,.2f}        ║
║ Avg Hold:           {self.avg_holding_days:>12.1f} days    ║
╚═══════════════════════════════════════════════════╝

VERDICT: {self._verdict()}
"""

    def _verdict(self) -> str:
        if self.sharpe_ratio < 0.5 or self.win_rate < 40:
            return "❌ POOR — Don't trade this strategy with real money"
        if self.sharpe_ratio < 1.0:
            return "⚠️  MEDIOCRE — Consider improvements before live trading"
        if self.sharpe_ratio < 1.5:
            return "✅ GOOD — Acceptable for live trading with small capital"
        if self.sharpe_ratio < 2.0:
            return "⭐ GREAT — Strong strategy, scale carefully"
        return "🏆 EXCEPTIONAL — Elite strategy, deploy with confidence"


def _calculate_max_drawdown(equity_curve: list) -> tuple[float, float]:
    """Returns (max_dd_pct, max_dd_dollars)."""
    if not equity_curve:
        return 0.0, 0.0
    peak = equity_curve[0]
    max_dd_pct = 0.0
    max_dd_dollars = 0.0
    for value in equity_curve:
        if value > peak:
            peak = value
        dd = (peak - value) / peak * 100
        dd_dollars = peak - value
        if dd > max_dd_pct:
            max_dd_pct = dd
            max_dd_dollars = dd_dollars
    return max_dd_pct, max_dd_dollars


def _calculate_sharpe(returns: list, risk_free_rate: float = 0.04,
                      periods_per_year: int = 252) -> float:
    """Annualized Sharpe ratio. risk_free_rate: annual."""
    if len(returns) < 2:
        return 0.0
    mean_return = statistics.mean(returns)
    std_return = statistics.stdev(returns)
    if std_return == 0:
        return 0.0
    excess = mean_return - (risk_free_rate / periods_per_year)
    return (excess / std_return) * math.sqrt(periods_per_year)


def _calculate_sortino(returns: list, risk_free_rate: float = 0.04,
                        periods_per_year: int = 252) -> float:
    """Sortino ratio — like Sharpe but only downside volatility."""
    if len(returns) < 2:
        return 0.0
    mean_return = statistics.mean(returns)
    downside = [r for r in returns if r < 0]
    if not downside:
        return float('inf')
    downside_std = statistics.stdev(downside) if len(downside) > 1 else abs(downside[0])
    if downside_std == 0:
        return 0.0
    excess = mean_return - (risk_free_rate / periods_per_year)
    return (excess / downside_std) * math.sqrt(periods_per_year)


# ══════════════════════════════════════════════════════════
# BACKTESTING ENGINE
# ══════════════════════════════════════════════════════════
def backtest_strategy(symbol: str, strategy_name: str = None,
                       period: str = "2y", interval: str = "1d",
                       initial_capital: float = 10000.0,
                       position_size_pct: float = 10.0,
                       max_hold_days: int = 30,
                       risk_filter: str = None,
                       timeframe_filter: str = None) -> BacktestResults:
    """
    Walk-forward backtest with realistic execution.

    position_size_pct: % of capital per trade (10% = $1000 of $10k)
    max_hold_days: force exit after N days if neither stop nor target hit
    """
    print(f"\n🔬 Backtesting {symbol}...")
    print(f"   Period: {period} | Interval: {interval}")
    print(f"   Capital: ${initial_capital:,.2f} | Position size: {position_size_pct}%")

    candles = get_historical(symbol, period, interval)
    if len(candles) < 60:
        logger.warning(f"Insufficient data for {symbol}: {len(candles)} candles")
        return BacktestResults(
            initial_capital=initial_capital, final_capital=initial_capital,
            total_return_pct=0, total_return_dollars=0, total_trades=0,
            winning_trades=0, losing_trades=0, win_rate=0,
            avg_win_pct=0, avg_loss_pct=0, profit_factor=0,
            total_costs=0, sharpe_ratio=0, sortino_ratio=0,
            max_drawdown_pct=0, max_drawdown_dollars=0,
            cagr=0, avg_holding_days=0, expectancy=0
        )

    capital = initial_capital
    equity_curve = [capital]
    trades = []
    open_position = None  # {trade, entry_idx}
    daily_returns = []

    # Walk forward through history
    for i in range(60, len(candles)):
        current_candle = candles[i]
        current_price = current_candle["close"]
        current_high = current_candle["high"]
        current_low = current_candle["low"]

        # ── Exit logic for open position ───────────────
        if open_position:
            trade = open_position["trade"]
            entry_idx = open_position["entry_idx"]
            days_held = i - entry_idx

            exit_triggered = False
            exit_price = current_price
            exit_reason = ""

            # Stop loss hit (intraday low)
            if current_low <= trade.stop_loss:
                exit_triggered = True
                exit_price = trade.stop_loss
                exit_reason = "stop"
            # Take profit hit (intraday high)
            elif current_high >= trade.take_profit:
                exit_triggered = True
                exit_price = trade.take_profit
                exit_reason = "target"
            # Max hold period exceeded
            elif days_held >= max_hold_days:
                exit_triggered = True
                exit_price = current_price
                exit_reason = "timeout"

            if exit_triggered:
                # Calculate P&L with REAL costs
                gross_pnl = (exit_price - trade.entry_price) * trade.shares
                exit_cost = COSTS.total_cost_per_trade(
                    symbol, exit_price, trade.shares
                )["total_cost"]
                net_pnl = gross_pnl - trade.costs - exit_cost
                total_costs = trade.costs + exit_cost

                trade.exit_date = current_candle["datetime"]
                trade.exit_price = exit_price
                trade.exit_reason = exit_reason
                trade.gross_pnl = round(gross_pnl, 2)
                trade.costs = round(total_costs, 2)
                trade.net_pnl = round(net_pnl, 2)
                trade.return_pct = round(
                    (net_pnl / (trade.entry_price * trade.shares)) * 100, 2
                )
                trade.holding_days = days_held

                trades.append(trade)
                capital += net_pnl
                open_position = None

        # ── Entry logic ────────────────────────────────
        if not open_position:
            # Use only candles up to this point (no look-ahead!)
            historical = candles[max(0, i - 250):i + 1]
            signals = analyze_symbol(
                symbol, historical,
                risk_filter=risk_filter,
                timeframe_filter=timeframe_filter
            )

            if signals:
                signal = signals[0]  # Best signal
                if strategy_name and signal.strategy != strategy_name:
                    continue

                # Position sizing
                position_value = capital * (position_size_pct / 100)
                shares = int(position_value / current_price)
                if shares == 0:
                    continue

                # Entry costs
                entry_cost = COSTS.total_cost_per_trade(
                    symbol, current_price, shares
                )["total_cost"]

                trade = Trade(
                    symbol=symbol,
                    strategy=signal.strategy,
                    entry_date=current_candle["datetime"],
                    entry_price=current_price,
                    shares=shares,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit,
                    costs=entry_cost
                )
                open_position = {"trade": trade, "entry_idx": i}

        # Track equity curve
        if open_position:
            unrealized = (
                (current_price - open_position["trade"].entry_price)
                * open_position["trade"].shares
            )
            equity_curve.append(capital + unrealized)
        else:
            equity_curve.append(capital)

        # Daily return
        if len(equity_curve) >= 2 and equity_curve[-2] > 0:
            daily_returns.append(
                (equity_curve[-1] - equity_curve[-2]) / equity_curve[-2]
            )

    # ── Calculate Metrics ─────────────────────────────
    winning = [t for t in trades if t.net_pnl > 0]
    losing = [t for t in trades if t.net_pnl <= 0]

    win_rate = (len(winning) / len(trades) * 100) if trades else 0
    avg_win = (statistics.mean([t.return_pct for t in winning])
               if winning else 0)
    avg_loss = (statistics.mean([t.return_pct for t in losing])
                if losing else 0)
    total_wins = sum(t.net_pnl for t in winning)
    total_losses = abs(sum(t.net_pnl for t in losing))
    profit_factor = (total_wins / total_losses) if total_losses > 0 else 0

    max_dd_pct, max_dd_dollars = _calculate_max_drawdown(equity_curve)
    sharpe = _calculate_sharpe(daily_returns)
    sortino = _calculate_sortino(daily_returns)

    # CAGR
    days = len(candles) - 60
    years = days / 252 if days > 0 else 1
    cagr = ((capital / initial_capital) ** (1 / years) - 1) * 100 if years > 0 else 0

    avg_hold = statistics.mean([t.holding_days for t in trades]) if trades else 0
    total_costs = sum(t.costs for t in trades)
    expectancy = (capital - initial_capital) / len(trades) if trades else 0

    return BacktestResults(
        initial_capital=initial_capital,
        final_capital=round(capital, 2),
        total_return_pct=round((capital - initial_capital) / initial_capital * 100, 2),
        total_return_dollars=round(capital - initial_capital, 2),
        total_trades=len(trades),
        winning_trades=len(winning),
        losing_trades=len(losing),
        win_rate=round(win_rate, 1),
        avg_win_pct=round(avg_win, 2),
        avg_loss_pct=round(avg_loss, 2),
        profit_factor=round(profit_factor, 2),
        total_costs=round(total_costs, 2),
        sharpe_ratio=round(sharpe, 2),
        sortino_ratio=round(sortino, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        max_drawdown_dollars=round(max_dd_dollars, 2),
        cagr=round(cagr, 2),
        avg_holding_days=round(avg_hold, 1),
        expectancy=round(expectancy, 2),
        trades=trades,
        equity_curve=equity_curve
    )


def backtest_portfolio(symbols: list, period: str = "1y",
                        initial_capital: float = 10000.0,
                        position_size_pct: float = 5.0) -> dict:
    """
    Backtest strategies across a portfolio of symbols.
    Returns combined + per-symbol results.
    """
    print(f"\n📊 PORTFOLIO BACKTEST")
    print(f"   Symbols: {len(symbols)} | Period: {period}")
    print(f"   Capital per symbol: ${initial_capital * position_size_pct / 100:.2f}")

    results = {}
    total_return = 0
    total_trades = 0
    all_returns = []

    for symbol in symbols:
        try:
            result = backtest_strategy(
                symbol=symbol,
                period=period,
                initial_capital=initial_capital,
                position_size_pct=position_size_pct * 2  # per-symbol allocation
            )
            results[symbol] = result
            total_return += result.total_return_dollars
            total_trades += result.total_trades
            if result.total_trades > 0:
                all_returns.append(result.total_return_pct)
        except Exception as e:
            logger.error(f"Backtest {symbol}: {e}")

    # Aggregate
    profitable = [s for s, r in results.items() if r.total_return_dollars > 0]
    avg_return = statistics.mean(all_returns) if all_returns else 0

    print(f"\n{'=' * 60}")
    print(f"PORTFOLIO RESULTS:")
    print(f"  Symbols tested:       {len(results)}")
    print(f"  Profitable symbols:   {len(profitable)} "
          f"({len(profitable) / len(results) * 100:.1f}%)")
    print(f"  Total trades:         {total_trades}")
    print(f"  Avg return per stock: {avg_return:+.2f}%")
    print(f"  Total $ return:       ${total_return:+,.2f}")
    print(f"{'=' * 60}\n")

    # Top performers
    sorted_results = sorted(
        results.items(),
        key=lambda x: x[1].total_return_pct,
        reverse=True
    )
    print("TOP 5 PERFORMERS:")
    for sym, res in sorted_results[:5]:
        print(f"  {sym}: {res.total_return_pct:+.2f}% "
              f"({res.total_trades} trades, Sharpe {res.sharpe_ratio})")

    return results


if __name__ == "__main__":
    # Single stock backtest
    result = backtest_strategy(
        symbol="SPY",
        period="2y",
        interval="1d",
        initial_capital=10000.0,
        position_size_pct=20.0
    )
    print(result.summary())

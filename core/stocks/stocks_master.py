"""
smart-alpha/core/stocks/stocks_master.py
Stocks Master Orchestrator
End-to-end pipeline: Scan → Analyze → Risk Check → Execute → Track
"""

import logging
import threading
import time
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR, STARTING_CAPITAL
from core.database.db import get_connection, log_audit
from core.security.auth import is_system_active

from core.stocks.data_layer import (
    WATCHLIST, ALL_SYMBOLS, get_historical, sync_watchlist, COSTS
)
from core.stocks.strategies.strategies import analyze_symbol, ALL_STRATEGIES
from core.stocks.risk.risk_manager import (
    approve_trade, calculate_portfolio_risk, check_drawdown_limit,
    LIMITS, get_open_positions
)
from core.stocks.backtesting.engine import (
    backtest_strategy, backtest_portfolio
)

logger = logging.getLogger(__name__)


class StocksMaster:
    """Master controller for the entire stocks trading system."""

    def __init__(self, capital: float = None,
                 paper_trading: bool = True):
        self.capital = capital or STARTING_CAPITAL
        self.peak_capital = self.capital
        self.daily_open_capital = self.capital
        self.paper_trading = paper_trading
        self.broker = None
        self.signals = []
        self.executed_trades = []
        self._lock = threading.Lock()

    def initialize(self):
        """Initialize broker connection."""
        print("=" * 60)
        print("  STOCKS MASTER — Initialization")
        print("=" * 60)
        print(f"  Mode: {'PAPER TRADING 📝' if self.paper_trading else 'LIVE TRADING 💰'}")
        print(f"  Capital: ${self.capital:,.2f}")
        print(f"  Watchlist: {len(ALL_SYMBOLS)} symbols")
        print(f"  Strategies: {len(ALL_STRATEGIES)} active")

        try:
            from core.stocks.brokers.brokers import AlpacaBroker
            self.broker = AlpacaBroker(paper=self.paper_trading)
            if self.broker.api_key:
                acc = self.broker.get_account()
                if acc:
                    self.capital = float(acc.get("cash", self.capital))
                    print(f"  ✅ Alpaca connected: ${self.capital:,.2f}")
                else:
                    print(f"  ⚠️  Alpaca keys set but connection failed")
            else:
                print(f"  ⚠️  Alpaca keys not set — running in simulation mode")
        except Exception as e:
            logger.error(f"Broker init: {e}")
        print()

    # ── Scan Pipeline ─────────────────────────────────
    def scan_watchlist(self, category: str = None,
                        risk_filter: str = None,
                        timeframe_filter: str = None) -> list:
        """
        Scan the entire watchlist for trading signals.
        Returns list of signals sorted by net expected return.
        """
        symbols = WATCHLIST.get(category, ALL_SYMBOLS) if category else ALL_SYMBOLS
        print(f"🔍 Scanning {len(symbols)} symbols...")
        print(f"   Risk filter: {risk_filter or 'all'}")
        print(f"   Timeframe filter: {timeframe_filter or 'all'}")

        all_signals = []
        for i, symbol in enumerate(symbols, 1):
            try:
                candles = get_historical(symbol, "1y", "1d")
                if not candles:
                    continue
                signals = analyze_symbol(
                    symbol, candles,
                    risk_filter=risk_filter,
                    timeframe_filter=timeframe_filter
                )
                all_signals.extend(signals)
                if i % 10 == 0:
                    print(f"   Scanned {i}/{len(symbols)} | "
                          f"Signals so far: {len(all_signals)}")
                time.sleep(0.1)  # Rate limit
            except Exception as e:
                logger.error(f"Scan {symbol}: {e}")

        # Sort by net expected return (after costs)
        all_signals.sort(key=lambda s: s.net_expected_return_pct, reverse=True)

        with self._lock:
            self.signals = all_signals

        print(f"\n   ✅ Scan complete: {len(all_signals)} signals found")
        if all_signals:
            print(f"   🏆 Best signal: {all_signals[0].symbol} "
                  f"({all_signals[0].strategy}) "
                  f"+{all_signals[0].net_expected_return_pct}% net")
        return all_signals

    # ── Trade Execution ───────────────────────────────
    def execute_top_signals(self, max_trades: int = 3) -> list:
        """
        Execute top N signals through approval gate + broker.
        Stops if portfolio limits are reached.
        """
        if not self.signals:
            print("⚠️  No signals to execute. Run scan_watchlist() first.")
            return []

        # Pre-flight risk checks
        dd_check = check_drawdown_limit(self.capital, self.peak_capital)
        if dd_check["status"] == "BREACH":
            print(f"🚨 {dd_check['action']}")
            return []

        executed = []
        for signal in self.signals[:max_trades]:
            # Check portfolio capacity
            open_positions = get_open_positions()
            portfolio_risk = calculate_portfolio_risk(open_positions, self.capital)
            if not portfolio_risk["can_open_new"]:
                print(f"⚠️  Portfolio at capacity: {portfolio_risk['warnings']}")
                break

            # Approval gate
            approval = approve_trade(
                symbol=signal.symbol,
                entry_price=signal.entry_price,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
                capital=self.capital
            )

            if not approval["approved"]:
                print(f"❌ {signal.symbol} rejected: {approval.get('reason')}")
                continue

            print(f"\n🎯 EXECUTING: {signal.symbol} ({signal.strategy})")
            print(f"   Entry: ${signal.entry_price} x {approval['shares']} shares")
            print(f"   Stop: ${signal.stop_loss} | Target: ${signal.take_profit}")
            print(f"   Position: ${approval['position_value']} "
                  f"({approval['max_loss_pct']}% risk)")
            print(f"   Net expected: +{signal.net_expected_return_pct}%")

            # Execute via broker (or simulate)
            if self.broker and self.broker.api_key:
                result = self.broker.place_bracket_order(
                    symbol=signal.symbol,
                    qty=approval["shares"],
                    entry_price=signal.entry_price,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit
                )
                executed.append({
                    "signal": signal.to_dict(),
                    "approval": approval,
                    "broker_result": result,
                    "executed_at": datetime.utcnow().isoformat()
                })
            else:
                # Simulation mode
                print("   📝 SIMULATED (no broker connected)")
                executed.append({
                    "signal": signal.to_dict(),
                    "approval": approval,
                    "simulated": True,
                    "executed_at": datetime.utcnow().isoformat()
                })

            self._store_trade(signal, approval)
            log_audit("stock_trade_executed", "stocks_master",
                      f"{signal.symbol} {signal.strategy}")

        with self._lock:
            self.executed_trades.extend(executed)

        return executed

    def _store_trade(self, signal, approval):
        """Store trade in database."""
        conn = get_connection()
        try:
            conn.execute("""
                INSERT INTO trade_log
                    (market_id, market_question, signal_source, signal_strength,
                     recommended_size, actual_size, status, opened_at)
                VALUES (?, ?, ?, ?, ?, ?, 'open', CURRENT_TIMESTAMP)
            """, (
                f"stock_{signal.symbol}",
                f"{signal.strategy} on {signal.symbol}",
                signal.strategy,
                signal.confidence / 100,
                approval["position_value"],
                approval["position_value"],
            ))
            conn.commit()
        except Exception as e:
            logger.error(f"_store_trade: {e}")
        finally:
            conn.close()

    # ── Backtesting ───────────────────────────────────
    def backtest_full_system(self, period: str = "2y",
                              symbols: list = None) -> dict:
        """Backtest the full system across symbols + strategies."""
        symbols = symbols or (
            WATCHLIST["us_megacap"][:5] + WATCHLIST["etfs"][:5]
        )
        print(f"\n🔬 FULL SYSTEM BACKTEST")
        print(f"   Symbols: {symbols}")
        print(f"   Period: {period}")
        return backtest_portfolio(
            symbols=symbols,
            period=period,
            initial_capital=self.capital,
            position_size_pct=10.0
        )

    # ── Continuous Run ────────────────────────────────
    def run_live_loop(self, scan_interval_minutes: int = 60,
                       max_trades_per_scan: int = 3,
                       category: str = None):
        """
        Continuous trading loop.
        Scans market every N minutes, executes top signals.
        """
        if self.broker and self.broker.api_key:
            if not self.broker.is_market_open():
                print("⚠️  Market closed. Will start scanning when open.")

        print(f"🔄 Live loop started (scan every {scan_interval_minutes} min)")
        print("   Press Ctrl+C to stop.\n")

        cycle = 0
        while is_system_active():
            try:
                cycle += 1
                print(f"\n--- Cycle {cycle} [{datetime.utcnow().strftime('%H:%M:%S')}] ---")

                # Skip if market closed
                if (self.broker and self.broker.api_key
                        and not self.broker.is_market_open()):
                    print("Market closed — sleeping 5 min")
                    time.sleep(300)
                    continue

                self.scan_watchlist(category=category)
                self.execute_top_signals(max_trades=max_trades_per_scan)

                # Update peak capital
                if self.broker and self.broker.api_key:
                    current = self.broker.get_equity()
                    if current > self.peak_capital:
                        self.peak_capital = current

                print(f"\nNext scan in {scan_interval_minutes} min...")
                time.sleep(scan_interval_minutes * 60)

            except KeyboardInterrupt:
                print("\n👋 Live loop stopped")
                break
            except Exception as e:
                logger.error(f"Loop cycle error: {e}")
                time.sleep(60)


if __name__ == "__main__":
    master = StocksMaster(capital=10000.0, paper_trading=True)
    master.initialize()

    # Single scan
    signals = master.scan_watchlist(category="etfs")

    # Show top 5
    print("\n" + "=" * 60)
    print("TOP 5 SIGNALS:")
    print("=" * 60)
    for sig in signals[:5]:
        print(f"\n  {sig.symbol} ({sig.strategy})")
        print(f"    Action: {sig.action} @ ${sig.entry_price}")
        print(f"    Stop: ${sig.stop_loss} | Target: ${sig.take_profit}")
        print(f"    R/R: {sig.risk_reward_ratio}:1")
        print(f"    Net expected: +{sig.net_expected_return_pct}% (after costs)")
        print(f"    Reasoning: {sig.reasoning}")

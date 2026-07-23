"""
smart-alpha/core/stocks/brokers/brokers.py
Broker Integrations — Stock execution

Brokers:
- Alpaca: US stocks, FREE, official API, paper trading + live ✅ RECOMMENDED for start
- Interactive Brokers: Best execution, US + EU + global, $0.0035/share
- Trade Republic (Germany): €1/trade, mobile-first
- DEGIRO (EU): Cheap European broker

⚠️ All brokers required for LIVE trading. Paper trading available with Alpaca.
"""

import os
import logging
import requests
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


# ══════════════════════════════════════════════════════════
# ALPACA — US Stocks, FREE, Best for Starting
# Paper trading: unlimited free
# Live trading: free, $0 commission
# Sign up: alpaca.markets
# ══════════════════════════════════════════════════════════
class AlpacaBroker:
    """
    Alpaca broker integration.
    Set ALPACA_KEY, ALPACA_SECRET, ALPACA_PAPER (true/false) in .env
    """

    def __init__(self, paper: bool = True):
        self.api_key = os.getenv("ALPACA_API_KEY", "")
        self.secret_key = os.getenv("ALPACA_SECRET_KEY", "")
        self.paper = paper
        if paper:
            self.base_url = "https://paper-api.alpaca.markets"
        else:
            self.base_url = "https://api.alpaca.markets"
        self.data_url = "https://data.alpaca.markets"

    def _headers(self) -> dict:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.secret_key,
            "Content-Type": "application/json"
        }

    def _request(self, method: str, endpoint: str,
                  data: dict = None) -> dict | None:
        if not self.api_key:
            logger.warning("ALPACA_API_KEY not set")
            return None
        try:
            url = f"{self.base_url}{endpoint}"
            r = requests.request(method, url, headers=self._headers(),
                                  json=data, timeout=10)
            r.raise_for_status()
            return r.json() if r.content else {}
        except requests.RequestException as e:
            logger.error(f"Alpaca {method} {endpoint}: {e}")
            return None

    # ── Account ───────────────────────────────────────
    def get_account(self) -> dict:
        """Get account info — balance, buying power, equity."""
        return self._request("GET", "/v2/account") or {}

    def get_balance(self) -> float:
        """Get cash available."""
        acc = self.get_account()
        return float(acc.get("cash", 0))

    def get_buying_power(self) -> float:
        """Get buying power (includes margin if enabled)."""
        acc = self.get_account()
        return float(acc.get("buying_power", 0))

    def get_equity(self) -> float:
        """Get total portfolio value."""
        acc = self.get_account()
        return float(acc.get("equity", 0))

    # ── Positions ─────────────────────────────────────
    def get_positions(self) -> list:
        """Get all open positions."""
        return self._request("GET", "/v2/positions") or []

    def get_position(self, symbol: str) -> dict:
        """Get specific position."""
        return self._request("GET", f"/v2/positions/{symbol}") or {}

    def close_position(self, symbol: str, qty: int = None) -> dict:
        """Close a position (or part of it)."""
        endpoint = f"/v2/positions/{symbol}"
        if qty:
            endpoint += f"?qty={qty}"
        result = self._request("DELETE", endpoint)
        log_audit("alpaca_close", "broker",
                  f"Closed {symbol} qty={qty or 'all'}")
        return result or {}

    # ── Orders ────────────────────────────────────────
    @require_active_system
    def place_market_order(self, symbol: str, qty: int,
                            side: str = "buy") -> dict:
        """Place a market order."""
        order = {
            "symbol": symbol.upper(),
            "qty": qty,
            "side": side.lower(),
            "type": "market",
            "time_in_force": "day"
        }
        result = self._request("POST", "/v2/orders", order)
        if result:
            log_audit("alpaca_market_order", "broker",
                      f"{side.upper()} {qty} {symbol}")
            print(f"📤 Market order: {side.upper()} {qty} {symbol}")
        return result or {}

    @require_active_system
    def place_bracket_order(self, symbol: str, qty: int,
                             entry_price: float,
                             stop_loss: float,
                             take_profit: float) -> dict:
        """
        Place bracket order: entry + stop loss + take profit
        This is the SAFEST way to trade — guarantees risk management.
        """
        order = {
            "symbol": symbol.upper(),
            "qty": qty,
            "side": "buy",
            "type": "limit",
            "limit_price": entry_price,
            "time_in_force": "gtc",
            "order_class": "bracket",
            "stop_loss": {"stop_price": stop_loss},
            "take_profit": {"limit_price": take_profit}
        }
        result = self._request("POST", "/v2/orders", order)
        if result:
            log_audit("alpaca_bracket", "broker",
                      f"BRACKET {qty} {symbol} entry={entry_price} "
                      f"SL={stop_loss} TP={take_profit}")
            print(f"📤 Bracket order: BUY {qty} {symbol} @ ${entry_price}")
            print(f"   Stop: ${stop_loss} | Target: ${take_profit}")
        return result or {}

    @require_active_system
    def place_limit_order(self, symbol: str, qty: int,
                           limit_price: float,
                           side: str = "buy") -> dict:
        """Place a limit order — only fills at price or better."""
        order = {
            "symbol": symbol.upper(),
            "qty": qty,
            "side": side.lower(),
            "type": "limit",
            "limit_price": limit_price,
            "time_in_force": "day"
        }
        return self._request("POST", "/v2/orders", order) or {}

    def get_orders(self, status: str = "open") -> list:
        """Get orders. status: open, closed, all"""
        return self._request("GET", f"/v2/orders?status={status}") or []

    def cancel_order(self, order_id: str) -> dict:
        """Cancel a specific order."""
        return self._request("DELETE", f"/v2/orders/{order_id}") or {}

    def cancel_all_orders(self) -> dict:
        """Cancel ALL open orders. EMERGENCY USE."""
        result = self._request("DELETE", "/v2/orders") or {}
        log_audit("alpaca_cancel_all", "broker", "ALL orders cancelled")
        return result

    # ── Market Data ───────────────────────────────────
    def get_latest_quote(self, symbol: str) -> dict:
        """Get latest bid/ask quote."""
        try:
            r = requests.get(
                f"{self.data_url}/v2/stocks/{symbol}/quotes/latest",
                headers=self._headers(),
                timeout=5
            )
            return r.json() if r.ok else {}
        except Exception as e:
            logger.error(f"get_latest_quote {symbol}: {e}")
            return {}

    def get_market_clock(self) -> dict:
        """Check if market is open and next open/close times."""
        return self._request("GET", "/v2/clock") or {}

    def is_market_open(self) -> bool:
        """Check if US market is currently open."""
        clock = self.get_market_clock()
        return clock.get("is_open", False)

    # ── Portfolio Performance ────────────────────────
    def get_portfolio_history(self, period: str = "1M") -> dict:
        """
        Get portfolio performance history.
        period: 1D, 1W, 1M, 3M, 1A (year)
        """
        return self._request(
            "GET", f"/v2/account/portfolio/history?period={period}"
        ) or {}


# ══════════════════════════════════════════════════════════
# INTERACTIVE BROKERS — Best execution, requires TWS/Gateway
# Need: ib_insync library + Trader Workstation running
# ══════════════════════════════════════════════════════════
class InteractiveBrokers:
    """
    IBKR via ib_insync. Requires:
      pip install ib_insync
      Trader Workstation OR IB Gateway running locally
      Port 7497 (paper) or 7496 (live)
    """
    def __init__(self, paper: bool = True):
        self.port = 7497 if paper else 7496
        self.host = "127.0.0.1"
        self.client_id = 1
        self.ib = None

    def connect(self) -> bool:
        try:
            from ib_insync import IB
            self.ib = IB()
            self.ib.connect(self.host, self.port, clientId=self.client_id)
            logger.info(f"IBKR connected on port {self.port}")
            return True
        except ImportError:
            logger.error("Run: pip install ib_insync")
            return False
        except Exception as e:
            logger.error(f"IBKR connect: {e}")
            return False

    def get_account_summary(self) -> dict:
        if not self.ib:
            return {}
        try:
            summary = self.ib.accountSummary()
            return {item.tag: item.value for item in summary}
        except Exception as e:
            logger.error(f"IBKR summary: {e}")
            return {}

    @require_active_system
    def place_order(self, symbol: str, qty: int, action: str = "BUY",
                     order_type: str = "MKT", limit_price: float = None) -> dict:
        if not self.ib:
            return {"error": "Not connected"}
        try:
            from ib_insync import Stock, MarketOrder, LimitOrder
            contract = Stock(symbol.upper(), "SMART", "USD")
            self.ib.qualifyContracts(contract)
            order = (LimitOrder(action, qty, limit_price)
                     if order_type == "LMT" else MarketOrder(action, qty))
            trade = self.ib.placeOrder(contract, order)
            log_audit("ibkr_order", "broker",
                      f"{action} {qty} {symbol} ({order_type})")
            return {"order_id": trade.order.orderId, "status": "submitted"}
        except Exception as e:
            logger.error(f"IBKR place_order: {e}")
            return {"error": str(e)}


# ══════════════════════════════════════════════════════════
# BROKER FACTORY — Choose right broker for the trade
# ══════════════════════════════════════════════════════════
def get_broker(broker_name: str = "alpaca", paper: bool = True):
    """Factory — get a broker instance."""
    if broker_name.lower() == "alpaca":
        return AlpacaBroker(paper=paper)
    elif broker_name.lower() == "ibkr":
        b = InteractiveBrokers(paper=paper)
        b.connect()
        return b
    else:
        raise ValueError(f"Unknown broker: {broker_name}")


def execute_signal_via_broker(signal: dict, capital: float,
                                 broker_name: str = "alpaca",
                                 paper: bool = True) -> dict:
    """
    Execute a trading signal through a broker.
    Routes US stocks → Alpaca, EU stocks → IBKR.
    """
    symbol = signal["symbol"]

    # Auto-route based on symbol
    if symbol.endswith((".DE", ".AS", ".PA", ".SW", ".L")):
        broker_name = "ibkr"

    broker = get_broker(broker_name, paper=paper)

    # For Alpaca: use bracket order (safest)
    if isinstance(broker, AlpacaBroker):
        from core.stocks.risk.risk_manager import approve_trade
        approval = approve_trade(
            symbol=symbol,
            entry_price=signal["entry_price"],
            stop_loss=signal["stop_loss"],
            take_profit=signal["take_profit"],
            capital=capital
        )
        if not approval["approved"]:
            return {"executed": False, "reason": approval.get("reason")}

        result = broker.place_bracket_order(
            symbol=symbol,
            qty=approval["shares"],
            entry_price=signal["entry_price"],
            stop_loss=signal["stop_loss"],
            take_profit=signal["take_profit"]
        )
        return {"executed": True, "broker": "alpaca", "result": result,
                "approval": approval}

    return {"executed": False, "reason": "Broker not implemented"}


if __name__ == "__main__":
    print("=" * 60)
    print("  BROKER MODULE")
    print("=" * 60)

    print("\n📋 Available Brokers:")
    print("\n  1. ALPACA (RECOMMENDED for start)")
    print("     ✅ Free, paper trading unlimited")
    print("     ✅ Official API, easy integration")
    print("     ✅ $0 commissions on US stocks")
    print("     Sign up: alpaca.markets")

    print("\n  2. INTERACTIVE BROKERS")
    print("     ✅ Best execution, US + Europe + Global")
    print("     ✅ $0.0035/share commission")
    print("     ⚠️  Requires Trader Workstation running")
    print("     Sign up: interactivebrokers.com")

    print("\n  3. TRADE REPUBLIC (Germany)")
    print("     ✅ €1/trade flat")
    print("     ⚠️  No public API yet — manual execution")

    print("\n📋 To activate Alpaca:")
    print("  1. Sign up at alpaca.markets")
    print("  2. Generate API keys")
    print("  3. Add to .env: ALPACA_API_KEY + ALPACA_SECRET_KEY")
    print("  4. Start with PAPER trading (free, unlimited)")

    # Test connection if keys are set
    alpaca = AlpacaBroker(paper=True)
    if alpaca.api_key:
        acc = alpaca.get_account()
        if acc:
            print(f"\n✅ Alpaca PAPER account connected!")
            print(f"   Cash: ${float(acc.get('cash', 0)):,.2f}")
            print(f"   Equity: ${float(acc.get('equity', 0)):,.2f}")
            print(f"   Market open: {alpaca.is_market_open()}")

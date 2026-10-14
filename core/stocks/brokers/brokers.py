"""
SmartAlpha: core/stocks/brokers/brokers.py
Broker integrations for stock execution.

Brokers:
  Alpaca: US stocks, free, official API, paper and live trading
  Trading 212: US and EU stocks, Invest account, demo and live (see trading212.py)
  Interactive Brokers: best execution, US, EU and global, $0.0035 per share
  Trade Republic (Germany): EUR 1 per trade, no public API (manual execution)

Always start in paper or demo mode. Live trading needs explicit configuration per broker.
"""

import os
import logging
import requests
from pathlib import Path
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from core.database.db import log_audit
from core.security.auth import require_active_system
from core.stocks.brokers.trading212 import Trading212Broker, Trading212Error

load_dotenv(Path(__file__).resolve().parents[3] / "config" / ".env")
logger = logging.getLogger(__name__)

EU_SUFFIXES = (".DE", ".AS", ".PA", ".SW", ".L")


# ALPACA: US stocks, free, best for starting
# Paper trading: unlimited and free. Live trading: $0 commission.
# Sign up: alpaca.markets
class AlpacaBroker:
    """
    Alpaca broker integration.
    Set ALPACA_API_KEY and ALPACA_SECRET_KEY in config/.env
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

    # Account
    def get_account(self) -> dict:
        """Account info: balance, buying power, equity."""
        return self._request("GET", "/v2/account") or {}

    def get_balance(self) -> float:
        """Cash available."""
        acc = self.get_account()
        return float(acc.get("cash", 0))

    def get_buying_power(self) -> float:
        """Buying power (includes margin if enabled)."""
        acc = self.get_account()
        return float(acc.get("buying_power", 0))

    def get_equity(self) -> float:
        """Total portfolio value."""
        acc = self.get_account()
        return float(acc.get("equity", 0))

    # Positions
    def get_positions(self) -> list:
        """All open positions."""
        return self._request("GET", "/v2/positions") or []

    def get_position(self, symbol: str) -> dict:
        """A specific position."""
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

    # Orders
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
        Bracket order: entry, stop loss and take profit in one native order.
        The safest way to trade because risk management is attached at the broker.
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
        """Limit order: only fills at the price or better."""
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
        """Orders. status: open, closed, all"""
        return self._request("GET", f"/v2/orders?status={status}") or []

    def cancel_order(self, order_id: str) -> dict:
        """Cancel a specific order."""
        return self._request("DELETE", f"/v2/orders/{order_id}") or {}

    def cancel_all_orders(self) -> dict:
        """Cancel ALL open orders. Emergency use."""
        result = self._request("DELETE", "/v2/orders") or {}
        log_audit("alpaca_cancel_all", "broker", "ALL orders cancelled")
        return result

    # Market data
    def get_latest_quote(self, symbol: str) -> dict:
        """Latest bid and ask quote."""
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
        """Whether the market is open, plus next open and close times."""
        return self._request("GET", "/v2/clock") or {}

    def is_market_open(self) -> bool:
        """Whether the US market is currently open."""
        clock = self.get_market_clock()
        return clock.get("is_open", False)

    # Portfolio performance
    def get_portfolio_history(self, period: str = "1M") -> dict:
        """
        Portfolio performance history.
        period: 1D, 1W, 1M, 3M, 1A (year)
        """
        return self._request(
            "GET", f"/v2/account/portfolio/history?period={period}"
        ) or {}


# INTERACTIVE BROKERS: best execution, requires TWS or IB Gateway
# Needs the ib_insync library and Trader Workstation running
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


# BROKER FACTORY: choose the right broker for the trade
def get_broker(broker_name: str = "alpaca", paper: bool = True):
    """Factory: get a broker instance. Names: alpaca, trading212 (or t212), ibkr."""
    name = broker_name.lower()
    if name == "alpaca":
        return AlpacaBroker(paper=paper)
    if name in ("trading212", "t212"):
        return Trading212Broker(paper=paper)
    if name == "ibkr":
        b = InteractiveBrokers(paper=paper)
        b.connect()
        return b
    raise ValueError(f"Unknown broker: {broker_name}")


def execute_signal_via_broker(signal: dict, capital: float,
                              broker_name: str = "alpaca",
                              paper: bool = True) -> dict:
    """
    Execute a trading signal through a broker.
    Alpaca cannot trade EU listings, so EU symbols sent to Alpaca are routed to IBKR.
    Trading 212 handles both US and EU listings itself.
    """
    symbol = signal["symbol"]

    if broker_name.lower() == "alpaca" and symbol.endswith(EU_SUFFIXES):
        broker_name = "ibkr"

    try:
        broker = get_broker(broker_name, paper=paper)
    except (ValueError, Trading212Error) as e:
        return {"executed": False, "reason": str(e)}

    if isinstance(broker, (AlpacaBroker, Trading212Broker)):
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
        broker_label = "alpaca" if isinstance(broker, AlpacaBroker) else "trading212"
        if not result or "error" in result:
            reason = (result or {}).get("error", "order rejected or broker unreachable")
            return {"executed": False, "broker": broker_label, "reason": reason,
                    "uncertain": bool((result or {}).get("uncertain")), "approval": approval}
        return {"executed": True, "broker": broker_label, "result": result,
                "approval": approval}

    return {"executed": False, "reason": "Broker not implemented"}


if __name__ == "__main__":
    print("=" * 60)
    print("  BROKER MODULE")
    print("=" * 60)

    print("\n📋 Available Brokers:")
    print("\n  1. ALPACA")
    print("     ✅ Free, paper trading unlimited")
    print("     ✅ $0 commissions on US stocks")
    print("     Sign up: alpaca.markets")

    print("\n  2. TRADING 212")
    print("     ✅ Demo account with practice money")
    print("     ✅ US and EU stocks, fractional shares")
    print("     ⚠️  Brackets emulated: run manage_brackets() on a schedule")

    print("\n  3. INTERACTIVE BROKERS")
    print("     ✅ Best execution, US, Europe and global")
    print("     ⚠️  Requires Trader Workstation running")

    print("\n  4. TRADE REPUBLIC (Germany)")
    print("     ⚠️  No public API: manual execution only")

    alpaca = AlpacaBroker(paper=True)
    if alpaca.api_key:
        acc = alpaca.get_account()
        if acc:
            print(f"\n✅ Alpaca PAPER account connected")
            print(f"   Cash: ${float(acc.get('cash', 0)):,.2f}")
            print(f"   Equity: ${float(acc.get('equity', 0)):,.2f}")

    t212 = Trading212Broker(paper=True)
    if t212.api_key:
        acc = t212.get_account()
        if acc:
            print(f"\n✅ Trading 212 DEMO account connected")
            print(f"   Free cash: {(acc.get('cash') or {}).get('availableToTrade')} {acc.get('currency')}")
            print(f"   Total value: {acc.get('totalValue')} {acc.get('currency')}")

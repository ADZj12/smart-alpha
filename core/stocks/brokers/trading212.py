"""
SmartAlpha: core/stocks/brokers/trading212.py
Trading 212 broker integration (Public API v0, beta).

Environments
  Demo (practice money): https://demo.trading212.com/api/v0
  Live (real money):     https://live.trading212.com/api/v0

Design notes
  * Same public interface as AlpacaBroker, so strategies switch brokers via get_broker().
  * Sell orders are sent with a negative quantity (API convention). Callers always pass
    a positive qty plus side="buy" or side="sell"; the sign is handled here.
  * Order endpoints are NOT idempotent. A POST is only retried after HTTP 429 (request
    rejected, nothing executed). Timeouts and connection errors on POST are never retried:
    they are reported as uncertain and audited, so nothing is ever bought twice.
  * The API has no native bracket order. place_bracket_order() emulates one:
      1. entry order (market by default, works in demo and live)
      2. once filled, a GOOD_TILL_CANCEL stop sell order at stop_loss (exchange side)
      3. take profit is monitored in software by manage_brackets()
    If the exchange rejects the stop order, the stop is enforced in software as well.
    manage_brackets() MUST run on a schedule (every 30 to 60 seconds) while trades are open.
    Software protection only works while SmartAlpha is running.
  * Rate limits are per account. Each endpoint is paced by its documented limit and the
    rate limit response headers are honoured. Run only ONE process per account against the API.
  * Kill switch: new entries require an active system (require_active_system).
    Exits and protective orders are deliberately NOT blocked, so risk can always be reduced.

Environment variables (config/.env)
  T212_API_KEY, T212_API_SECRET            demo (practice) key pair
  T212_LIVE_API_KEY, T212_LIVE_API_SECRET  live key pair (generated separately in live mode)
  T212_ALLOW_LIVE=true                     extra switch required before paper=False works
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.database.db import log_audit  # noqa: E402
from core.security.auth import require_active_system  # noqa: E402

load_dotenv(PROJECT_ROOT / "config" / ".env")
logger = logging.getLogger(__name__)

# Configuration

BASE_URLS = {
    "demo": "https://demo.trading212.com/api/v0",
    "live": "https://live.trading212.com/api/v0",
}
API_PREFIX = "/api/v0"
DATA_DIR = PROJECT_ROOT / "data"
REQUEST_TIMEOUT = 15
MAX_429_RETRIES = 3
INSTRUMENT_CACHE_TTL = 24 * 3600
EXCHANGE_CACHE_TTL = 600

# Minimum seconds between calls per endpoint, from the documented rate limits.
MIN_INTERVAL = {
    "summary": 5.0,        # 1 req / 5s
    "positions": 1.0,      # 1 req / 1s
    "orders_list": 5.0,    # 1 req / 5s
    "order_get": 1.0,      # 1 req / 1s
    "order_market": 1.2,   # 50 req / 1m
    "order_limit": 2.0,    # 1 req / 2s
    "order_stop": 2.0,     # 1 req / 2s
    "order_cancel": 1.2,
    "history": 3.0,        # 20 req / 1m
    "instruments": 50.0,   # 1 req / 50s
    "exchanges": 30.0,     # 1 req / 30s
}
ORDER_BUCKETS = {"market": "order_market", "limit": "order_limit", "stop": "order_stop"}

# Exchange suffix used in SmartAlpha symbols, mapped to accepted instrument currencies.
SUFFIX_CURRENCIES = {
    ".DE": {"EUR"},
    ".PA": {"EUR"},
    ".AS": {"EUR"},
    ".SW": {"CHF"},
    ".L": {"GBX", "GBP"},
}
TRADABLE_TYPES = {"STOCK", "ETF"}
OPEN_EVENT_TYPES = {"OPEN", "BREAK_END"}
TIME_VALIDITY = {"DAY", "GOOD_TILL_CANCEL"}

# Bracket lifecycle states
ENTRY_PENDING = "entry_pending"
PROTECTED = "protected"
EXITING = "exiting"
CLOSED = "closed"
MISSING_CHECKS_BEFORE_CLOSE = 2


# Errors

class Trading212Error(Exception):
    """Request failed with a definite outcome (nothing was executed)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class OrderUncertainError(Trading212Error):
    """A write request may or may not have reached Trading 212. Reconcile before retrying."""


# Helpers

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf8")
    os.replace(tmp, path)


def _position_ticker(position: dict) -> str:
    return (position.get("instrument") or {}).get("ticker") or position.get("ticker", "")


class _RateLimiter:
    """Thread safe per endpoint pacing with header driven backoff."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_allowed: dict[str, float] = {}

    def wait(self, bucket: str) -> None:
        with self._lock:
            now = time.monotonic()
            ready = self._next_allowed.get(bucket, 0.0)
            delay = max(0.0, ready - now)
            self._next_allowed[bucket] = max(now, ready) + MIN_INTERVAL.get(bucket, 1.0)
        if delay:
            time.sleep(delay)

    def block_until(self, bucket: str, epoch_seconds: float) -> None:
        wait = max(0.0, epoch_seconds - time.time())
        with self._lock:
            target = time.monotonic() + wait
            self._next_allowed[bucket] = max(self._next_allowed.get(bucket, 0.0), target)


# Broker

class Trading212Broker:
    """
    Trading 212 Invest account integration.
    Demo by default. Live needs paper=False, T212_LIVE_* keys and T212_ALLOW_LIVE=true.
    """

    def __init__(self, paper: bool = True):
        self.paper = paper
        self.env = "demo" if paper else "live"
        if paper:
            self.api_key = os.getenv("T212_API_KEY", "")
            secret = os.getenv("T212_API_SECRET", "")
        else:
            if os.getenv("T212_ALLOW_LIVE", "").strip().lower() != "true":
                raise Trading212Error(
                    "Live trading is blocked. Set T212_ALLOW_LIVE=true in config/.env deliberately."
                )
            self.api_key = os.getenv("T212_LIVE_API_KEY", "")
            secret = os.getenv("T212_LIVE_API_SECRET", "")

        self.base_url = BASE_URLS[self.env]
        self._session = requests.Session()
        self._session.auth = (self.api_key, secret)  # HTTP Basic: key as username, secret as password
        self._session.headers.update({"Accept": "application/json"})
        self._limiter = _RateLimiter()
        self._state_lock = threading.RLock()

        self._instrument_cache_file = DATA_DIR / f"t212_instruments_{self.env}.json"
        self._bracket_file = DATA_DIR / f"t212_brackets_{self.env}.json"
        self._instruments: list[dict] | None = None
        self._ticker_cache: dict[str, str] = {}
        self._exchanges: list[dict] | None = None
        self._exchanges_fetched_at = 0.0

    # Transport

    def _request(self, method: str, path: str, bucket: str, *,
                 json_body: dict | None = None, params: dict | None = None) -> Any:
        if not self.api_key:
            raise Trading212Error(f"Trading 212 {self.env} API key is not set in config/.env")

        url = f"{self.base_url}{path}"
        is_write = method.upper() != "GET"

        for attempt in range(MAX_429_RETRIES + 1):
            self._limiter.wait(bucket)
            try:
                resp = self._session.request(method, url, json=json_body, params=params,
                                             timeout=REQUEST_TIMEOUT)
            except requests.RequestException as exc:
                if is_write:
                    raise OrderUncertainError(
                        f"{method} {path} failed in transit ({exc.__class__.__name__}); outcome unknown"
                    ) from exc
                raise Trading212Error(f"{method} {path} failed: {exc}") from exc

            self._apply_rate_headers(bucket, resp)

            if resp.status_code == 429:
                if attempt < MAX_429_RETRIES:
                    logger.warning("T212 rate limited on %s %s, retry %d", method, path, attempt + 1)
                    continue
                raise Trading212Error(f"Rate limited on {method} {path}", status=429)
            if resp.status_code == 408 and is_write:
                raise OrderUncertainError(f"{method} {path} timed out on the server; outcome unknown")
            if resp.status_code >= 400:
                raise Trading212Error(self._describe_error(resp), status=resp.status_code)
            return resp.json() if resp.content else {}

        raise Trading212Error(f"Rate limited on {method} {path}", status=429)

    def _apply_rate_headers(self, bucket: str, resp: requests.Response) -> None:
        remaining = resp.headers.get("x-ratelimit-remaining")
        reset = resp.headers.get("x-ratelimit-reset")
        try:
            exhausted = remaining is not None and int(remaining) <= 0
        except ValueError:
            exhausted = False
        if resp.status_code != 429 and not exhausted:
            return
        until = time.time() + max(MIN_INTERVAL.get(bucket, 1.0), 5.0)
        if reset:
            try:
                value = float(reset)
                until = value / 1000.0 if value > 1e12 else value
            except ValueError:
                pass
        self._limiter.block_until(bucket, until + 0.25)

    def _describe_error(self, resp: requests.Response) -> str:
        body = resp.text[:300] if resp.text else ""
        if resp.status_code == 401:
            return f"401 Unauthorized: wrong key/secret or key belongs to the other environment ({self.env})"
        if resp.status_code == 403:
            return f"403 Forbidden: API key is missing a permission scope. {body}"
        if resp.status_code == 404:
            return f"404 Not found: {resp.request.method} {resp.url}"
        return f"HTTP {resp.status_code}: {body}"

    # Account

    def get_account(self) -> dict:
        """Account summary: cash, investments, totalValue, currency, id."""
        try:
            return self._request("GET", "/equity/account/summary", "summary")
        except Trading212Error as exc:
            logger.error("T212 get_account: %s", exc)
            return {}

    def get_balance(self) -> float:
        """Cash available to trade, in the account currency."""
        return float((self.get_account().get("cash") or {}).get("availableToTrade", 0))

    def get_buying_power(self) -> float:
        """Invest accounts have no margin, so buying power equals free cash."""
        return self.get_balance()

    def get_equity(self) -> float:
        """Total account value in the account currency."""
        return float(self.get_account().get("totalValue", 0))

    # Instruments

    def _load_instruments(self) -> list[dict]:
        if self._instruments is not None:
            return self._instruments

        cached: dict | None = None
        try:
            cached = json.loads(self._instrument_cache_file.read_text(encoding="utf8"))
        except FileNotFoundError:
            cached = None
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("T212 instrument cache unreadable, refetching: %s", exc)

        if cached and time.time() - cached.get("fetched_at", 0) < INSTRUMENT_CACHE_TTL:
            self._instruments = cached.get("items", [])
            return self._instruments

        try:
            items = self._request("GET", "/equity/metadata/instruments", "instruments")
        except Trading212Error:
            if cached:
                logger.warning("T212 instrument refresh failed, using stale cache")
                self._instruments = cached.get("items", [])
                return self._instruments
            raise

        _write_json_atomic(self._instrument_cache_file, {"fetched_at": time.time(), "items": items})
        self._instruments = items
        return items

    def resolve_ticker(self, symbol: str) -> str:
        """
        Map a SmartAlpha symbol to a Trading 212 ticker.
          AAPL     gives AAPL_US_EQ (US listing preferred when no suffix is given)
          SAP.DE   gives the EUR listing of SAP
          XXX_EQ   is passed through unchanged (already a Trading 212 ticker)
        Raises Trading212Error when the symbol is unknown or ambiguous; it never guesses.
        """
        raw = symbol.strip()
        if "_" in raw:
            return raw
        key = raw.upper()
        if key in self._ticker_cache:
            return self._ticker_cache[key]

        base, currencies = key, None
        for suffix, ccys in SUFFIX_CURRENCIES.items():
            if key.endswith(suffix):
                base, currencies = key[: len(key) - len(suffix)], ccys
                break

        candidates = [
            i for i in self._load_instruments()
            if (i.get("shortName") or "").upper() == base and i.get("type") in TRADABLE_TYPES
        ]
        if currencies:
            candidates = [i for i in candidates if i.get("currencyCode") in currencies]
        else:
            us_listings = [i for i in candidates if str(i.get("ticker", "")).endswith("_US_EQ")]
            candidates = us_listings or candidates

        if not candidates:
            raise Trading212Error(f"No tradable Trading 212 instrument found for {symbol}")
        if len(candidates) > 1:
            options = ", ".join(i.get("ticker", "?") for i in candidates[:6])
            raise Trading212Error(f"{symbol} is ambiguous on Trading 212 ({options}). Use the exact ticker.")

        ticker = candidates[0]["ticker"]
        self._ticker_cache[key] = ticker
        return ticker

    def _instrument(self, ticker: str) -> dict:
        for item in self._load_instruments():
            if item.get("ticker") == ticker:
                return item
        return {}

    # Positions

    def get_positions(self) -> list:
        """All open positions (raw Trading 212 objects)."""
        try:
            return self._request("GET", "/equity/positions", "positions") or []
        except Trading212Error as exc:
            logger.error("T212 get_positions: %s", exc)
            return []

    def get_position(self, symbol: str) -> dict:
        """Open position for one symbol, or {} if none."""
        try:
            ticker = self.resolve_ticker(symbol)
            items = self._request("GET", "/equity/positions", "positions", params={"ticker": ticker}) or []
        except Trading212Error as exc:
            logger.error("T212 get_position %s: %s", symbol, exc)
            return {}
        for item in items:
            if _position_ticker(item) == ticker and float(item.get("quantity", 0)) > 0:
                return item
        return {}

    def close_position(self, symbol: str, qty: float | None = None) -> dict:
        """
        Sell a position (all of it by default). Pending SELL orders on the ticker are cancelled
        first because they reserve shares. Not blocked by the kill switch: closing reduces risk.
        """
        try:
            ticker = self.resolve_ticker(symbol)
        except Trading212Error as exc:
            return {"error": str(exc)}

        position = self.get_position(ticker)
        if not position:
            return {"error": f"No open position in {ticker}"}

        cancelled = 0
        for order in self._open_orders_for(ticker, side="SELL"):
            self.cancel_order(order["id"])
            cancelled += 1
        self._drop_bracket(ticker, reason="manual close")
        if cancelled:
            time.sleep(1.0)  # let cancelled sells release reserved shares

        quantity = float(position.get("quantity", 0))
        sell_qty = min(float(qty), quantity) if qty else quantity
        result = self._place("market", {"ticker": ticker, "quantity": self._signed(sell_qty, "sell")},
                             f"CLOSE SELL {sell_qty} {ticker}")
        log_audit("t212_close", "broker", f"Closed {ticker} qty={sell_qty} env={self.env}")
        return result

    # Orders

    @staticmethod
    def _signed(qty: float, side: str) -> float:
        q = float(qty)
        if q <= 0:
            raise ValueError("qty must be positive; use side='sell' to sell")
        s = side.strip().lower()
        if s == "buy":
            return q
        if s == "sell":
            return q * -1
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")

    def _place(self, kind: str, body: dict, audit_desc: str) -> dict:
        """Single choke point for order placement. Never retries uncertain writes."""
        try:
            result = self._request("POST", f"/equity/orders/{kind}", ORDER_BUCKETS[kind], json_body=body)
        except OrderUncertainError as exc:
            logger.critical("T212 UNCERTAIN %s: %s. Check open orders and positions before retrying.",
                            audit_desc, exc)
            log_audit("t212_order_uncertain", "broker", f"{audit_desc} env={self.env}: {exc}")
            return {"error": str(exc), "uncertain": True}
        except Trading212Error as exc:
            logger.error("T212 rejected %s: %s", audit_desc, exc)
            log_audit("t212_order_rejected", "broker", f"{audit_desc} env={self.env}: {exc}")
            return {"error": str(exc)}

        log_audit(f"t212_{kind}_order", "broker",
                  f"{audit_desc} id={result.get('id')} status={result.get('status')} env={self.env}")
        logger.info("T212 %s order placed: %s (id=%s)", kind, audit_desc, result.get("id"))
        return result

    @require_active_system
    def place_market_order(self, symbol: str, qty: float, side: str = "buy",
                           extended_hours: bool = False) -> dict:
        """Market order. Queued until the next open if the market is closed."""
        try:
            ticker = self.resolve_ticker(symbol)
            body = {"ticker": ticker, "quantity": self._signed(qty, side), "extendedHours": extended_hours}
        except (Trading212Error, ValueError) as exc:
            return {"error": str(exc)}
        return self._place("market", body, f"{side.upper()} {qty} {ticker} MARKET")

    @require_active_system
    def place_limit_order(self, symbol: str, qty: float, limit_price: float,
                          side: str = "buy", time_validity: str = "DAY") -> dict:
        """Limit order: fills at limit_price or better."""
        if time_validity not in TIME_VALIDITY:
            return {"error": f"time_validity must be one of {sorted(TIME_VALIDITY)}"}
        try:
            ticker = self.resolve_ticker(symbol)
            body = {"ticker": ticker, "quantity": self._signed(qty, side),
                    "limitPrice": float(limit_price), "timeValidity": time_validity}
        except (Trading212Error, ValueError) as exc:
            return {"error": str(exc)}
        return self._place("limit", body, f"{side.upper()} {qty} {ticker} LIMIT {limit_price}")

    def place_stop_order(self, symbol: str, qty: float, stop_price: float,
                         side: str = "sell", time_validity: str = "GOOD_TILL_CANCEL") -> dict:
        """
        Stop order (market order once the last traded price hits stop_price).
        Not blocked by the kill switch, because a sell stop protects an existing position.
        """
        if time_validity not in TIME_VALIDITY:
            return {"error": f"time_validity must be one of {sorted(TIME_VALIDITY)}"}
        try:
            ticker = self.resolve_ticker(symbol)
            body = {"ticker": ticker, "quantity": self._signed(qty, side),
                    "stopPrice": float(stop_price), "timeValidity": time_validity}
        except (Trading212Error, ValueError) as exc:
            return {"error": str(exc)}
        return self._place("stop", body, f"{side.upper()} {qty} {ticker} STOP {stop_price}")

    def get_orders(self, status: str = "open") -> list:
        """status='open' returns pending orders; 'closed' or 'all' returns recent history."""
        if status == "open":
            try:
                return self._request("GET", "/equity/orders", "orders_list") or []
            except Trading212Error as exc:
                logger.error("T212 get_orders: %s", exc)
                return []
        return self.get_order_history()

    def get_order_history(self, max_items: int = 50) -> list:
        """Historical orders, newest first, following cursor pagination."""
        items: list = []
        path: str | None = f"/equity/history/orders?limit={min(max_items, 50)}"
        try:
            while path and len(items) < max_items:
                page = self._request("GET", path, "history") or {}
                items.extend(page.get("items", []))
                next_path = page.get("nextPagePath")
                path = next_path[len(API_PREFIX):] if next_path and next_path.startswith(API_PREFIX) else next_path
        except Trading212Error as exc:
            logger.error("T212 get_order_history: %s", exc)
        return items[:max_items]

    def get_order(self, order_id: int) -> dict:
        """A pending order by id, or {} when it is no longer pending (filled, cancelled, expired)."""
        try:
            return self._request("GET", f"/equity/orders/{order_id}", "order_get")
        except Trading212Error as exc:
            if exc.status != 404:
                logger.error("T212 get_order %s: %s", order_id, exc)
            return {}

    def cancel_order(self, order_id: int) -> dict:
        """Request cancellation. Not guaranteed if the order is already filling."""
        try:
            self._request("DELETE", f"/equity/orders/{order_id}", "order_cancel")
        except Trading212Error as exc:
            logger.error("T212 cancel_order %s: %s", order_id, exc)
            return {"error": str(exc)}
        log_audit("t212_cancel", "broker", f"Cancel requested id={order_id} env={self.env}")
        return {"cancel_requested": order_id}

    def cancel_all_orders(self) -> dict:
        """Cancel ALL pending orders. Emergency use. Software brackets are left tracked."""
        orders = self.get_orders("open")
        results = [self.cancel_order(o["id"]) for o in orders if "id" in o]
        failed = [r for r in results if "error" in r]
        log_audit("t212_cancel_all", "broker",
                  f"Cancel all: {len(results)} requested, {len(failed)} failed, env={self.env}")
        return {"requested": len(results), "failed": len(failed)}

    def _open_orders_for(self, ticker: str, side: str | None = None,
                         order_type: str | None = None, orders: list | None = None) -> list:
        source = orders if orders is not None else self.get_orders("open")
        return [
            o for o in source
            if o.get("ticker") == ticker
            and (side is None or o.get("side") == side)
            and (order_type is None or o.get("type") == order_type)
        ]

    # Market data

    def get_latest_quote(self, symbol: str) -> dict:
        """
        Trading 212 has no quote endpoint. Returns the current price only for held positions;
        use SmartAlpha's market data providers for quotes on anything else.
        """
        position = self.get_position(symbol)
        if not position:
            return {}
        return {"symbol": _position_ticker(position), "price": position.get("currentPrice"),
                "currency": (position.get("instrument") or {}).get("currency")}

    def _load_exchanges(self) -> list[dict]:
        if self._exchanges is not None and time.time() - self._exchanges_fetched_at < EXCHANGE_CACHE_TTL:
            return self._exchanges
        self._exchanges = self._request("GET", "/equity/metadata/exchanges", "exchanges") or []
        self._exchanges_fetched_at = time.time()
        return self._exchanges

    def is_market_open(self, symbol: str = "AAPL") -> bool:
        """True when the instrument's exchange is in its regular session right now."""
        try:
            schedule_id = self._instrument(self.resolve_ticker(symbol)).get("workingScheduleId")
            if schedule_id is None:
                return False
            now = datetime.now(timezone.utc)
            for exchange in self._load_exchanges():
                for schedule in exchange.get("workingSchedules", []):
                    if schedule.get("id") != schedule_id:
                        continue
                    past = [
                        e for e in schedule.get("timeEvents", [])
                        if datetime.fromisoformat(e["date"].replace("Z", "+00:00")) <= now
                    ]
                    if not past:
                        return False
                    last = max(past, key=lambda e: datetime.fromisoformat(e["date"].replace("Z", "+00:00")))
                    return last.get("type") in OPEN_EVENT_TYPES
        except (Trading212Error, KeyError, ValueError) as exc:
            logger.error("T212 is_market_open %s: %s", symbol, exc)
        return False

    def get_market_clock(self) -> dict:
        """Compatibility with AlpacaBroker (US session)."""
        return {"is_open": self.is_market_open("AAPL")}

    def get_portfolio_history(self, period: str = "1M") -> dict:
        """Not offered by the Trading 212 API. Use SmartAlpha's own equity log instead."""
        return {}

    # Brackets (entry, exchange stop, software take profit)

    def _load_brackets(self) -> dict:
        try:
            return json.loads(self._bracket_file.read_text(encoding="utf8"))
        except FileNotFoundError:
            return {}
        # Any other read error is raised on purpose: silently losing protection state is unsafe.

    def _save_brackets(self, brackets: dict) -> None:
        _write_json_atomic(self._bracket_file, brackets)

    def _drop_bracket(self, ticker: str, reason: str) -> None:
        with self._state_lock:
            brackets = self._load_brackets()
            if brackets.pop(ticker, None) is not None:
                self._save_brackets(brackets)
                log_audit("t212_bracket_dropped", "broker", f"{ticker}: {reason} env={self.env}")

    def get_brackets(self) -> dict:
        """Currently tracked brackets (for the dashboard)."""
        with self._state_lock:
            return self._load_brackets()

    @require_active_system
    def place_bracket_order(self, symbol: str, qty: float, entry_price: float,
                            stop_loss: float, take_profit: float,
                            entry_type: str = "market", wait_seconds: int = 20) -> dict:
        """
        Long entry with stop loss and take profit (emulated, see module notes).
        entry_type: "market" (default, live compatible) or "limit" (at entry_price, DAY).
        One bracket per ticker; refused if a position or bracket already exists.
        """
        try:
            if not (0 < stop_loss < entry_price < take_profit):
                raise ValueError("require 0 < stop_loss < entry_price < take_profit for a long bracket")
            if float(qty) <= 0:
                raise ValueError("qty must be positive")
            if entry_type not in ("market", "limit"):
                raise ValueError("entry_type must be 'market' or 'limit'")
            ticker = self.resolve_ticker(symbol)
        except (Trading212Error, ValueError) as exc:
            return {"error": str(exc)}

        with self._state_lock:
            brackets = self._load_brackets()
            if ticker in brackets:
                return {"error": f"A bracket for {ticker} is already active"}
            if self.get_position(ticker):
                return {"error": f"Position in {ticker} already exists; brackets need a flat start"}

            if entry_type == "market":
                body = {"ticker": ticker, "quantity": float(qty), "extendedHours": False}
            else:
                body = {"ticker": ticker, "quantity": float(qty),
                        "limitPrice": float(entry_price), "timeValidity": "DAY"}
            order = self._place(entry_type, body, f"BRACKET ENTRY BUY {qty} {ticker} {entry_type.upper()}")
            if "error" in order:
                return {"error": order["error"], "uncertain": order.get("uncertain", False)}

            brackets[ticker] = {
                "symbol": symbol, "ticker": ticker, "qty": float(qty),
                "entry_type": entry_type, "entry_order_id": order.get("id"),
                "entry_price": float(entry_price), "stop_loss": float(stop_loss),
                "take_profit": float(take_profit), "state": ENTRY_PENDING,
                "protection": None, "stop_order_id": None, "exit_order_id": None,
                "missing_checks": 0, "created_at": _now_iso(), "updated_at": _now_iso(),
            }
            self._save_brackets(brackets)

        log_audit("t212_bracket_open", "broker",
                  f"{ticker} qty={qty} entry={entry_price} SL={stop_loss} TP={take_profit} env={self.env}")

        deadline = time.monotonic() + max(0, wait_seconds)
        state = ENTRY_PENDING
        while state == ENTRY_PENDING and time.monotonic() < deadline:
            time.sleep(5)
            self.manage_brackets(only=[ticker])
            state = self.get_brackets().get(ticker, {}).get("state", CLOSED)

        return {"order": order, "bracket": self.get_brackets().get(ticker, {"state": state})}

    def manage_brackets(self, only: list[str] | None = None) -> list[dict]:
        """
        Advance every tracked bracket one step. Call every 30 to 60 seconds.
        Returns a list of events (filled, protected, take_profit, software_stop, closed, error).
        """
        with self._state_lock:
            brackets = self._load_brackets()
            targets = [t for t in brackets if only is None or t in only]
            if not targets:
                return []
            try:
                positions = {
                    _position_ticker(p): p
                    for p in self._request("GET", "/equity/positions", "positions") or []
                    if float(p.get("quantity", 0)) > 0
                }
                open_orders = self._request("GET", "/equity/orders", "orders_list") or []
            except Trading212Error as exc:
                logger.error("T212 manage_brackets snapshot failed: %s", exc)
                return [{"event": "error", "detail": str(exc)}]

            events: list[dict] = []
            for ticker in targets:
                bracket = brackets[ticker]
                try:
                    event = self._step_bracket(bracket, positions.get(ticker), open_orders)
                except Exception as exc:  # one broken bracket must not stop the others
                    logger.exception("T212 bracket %s step failed", ticker)
                    event = {"event": "error", "detail": str(exc)}
                if event:
                    event["ticker"] = ticker
                    events.append(event)
                bracket["updated_at"] = _now_iso()
                if bracket["state"] == CLOSED:
                    brackets.pop(ticker)
                    log_audit("t212_bracket_closed", "broker",
                              f"{ticker} reason={bracket.get('close_reason')} env={self.env}")
            self._save_brackets(brackets)
            return events

    def _step_bracket(self, b: dict, position: dict | None, open_orders: list) -> dict | None:
        ticker = b["ticker"]
        open_ids = {o.get("id") for o in open_orders}

        if b["state"] == ENTRY_PENDING:
            if b.get("entry_order_id") in open_ids:
                return None
            if position:
                b["qty"] = float(position.get("quantity", b["qty"]))
                event = self._protect(b, open_orders)
                follow = self._check_exits(b, position, open_orders)
                return follow or event
            b["missing_checks"] = b.get("missing_checks", 0) + 1
            if b["missing_checks"] >= MISSING_CHECKS_BEFORE_CLOSE:
                b["state"], b["close_reason"] = CLOSED, "entry_not_filled"
                return {"event": "entry_not_filled"}
            return None

        if b["state"] == PROTECTED:
            if not position:
                for order in self._open_orders_for(ticker, side="SELL", orders=open_orders):
                    self.cancel_order(order["id"])
                b["state"], b["close_reason"] = CLOSED, "position_closed"
                return {"event": "closed", "detail": "position no longer held (stop filled or manual sale)"}
            return self._check_exits(b, position, open_orders)

        if b["state"] == EXITING:
            if not position:
                b["state"] = CLOSED
                return {"event": "closed", "detail": b.get("close_reason")}
            if b.get("exit_order_id") not in open_ids:
                return self._exit(b, position, open_orders, b.get("close_reason", "retry_exit"))
            return None

        return None

    def _protect(self, b: dict, open_orders: list) -> dict:
        """Attach the exchange stop. Falls back to a software stop if the order is rejected."""
        ticker = b["ticker"]
        existing = self._open_orders_for(ticker, side="SELL", order_type="STOP", orders=open_orders)
        if existing:
            b["stop_order_id"], b["protection"] = existing[0]["id"], "exchange"
        else:
            body = {"ticker": ticker, "quantity": self._signed(b["qty"], "sell"),
                    "stopPrice": b["stop_loss"], "timeValidity": "GOOD_TILL_CANCEL"}
            stop = self._place("stop", body, f"BRACKET STOP SELL {b['qty']} {ticker} @ {b['stop_loss']}")
            if "error" in stop:
                b["protection"] = "software"
                logger.critical("T212 %s stop rejected, SOFTWARE stop active: %s", ticker, stop["error"])
                log_audit("t212_software_stop", "broker",
                          f"{ticker} stop at {b['stop_loss']} enforced in software env={self.env}")
            else:
                b["stop_order_id"], b["protection"] = stop.get("id"), "exchange"
                # Keep this cycle's snapshot current, so later checks do not place a duplicate stop.
                open_orders.append({"id": stop.get("id"), "ticker": ticker, "side": "SELL", "type": "STOP"})
        b["state"] = PROTECTED
        return {"event": "protected", "detail": b["protection"]}

    def _check_exits(self, b: dict, position: dict, open_orders: list) -> dict | None:
        price = float(position.get("currentPrice") or 0)
        if price <= 0:
            return None
        if price >= b["take_profit"]:
            return self._exit(b, position, open_orders, "take_profit")
        if b.get("protection") == "software" and price <= b["stop_loss"]:
            return self._exit(b, position, open_orders, "software_stop")
        if b.get("protection") == "exchange" and b.get("stop_order_id") not in {o.get("id") for o in open_orders}:
            logger.warning("T212 %s exchange stop missing (expired or cancelled), attaching it again", b["ticker"])
            return self._protect(b, open_orders)
        return None

    def _exit(self, b: dict, position: dict, open_orders: list, reason: str) -> dict:
        ticker = b["ticker"]
        for order in self._open_orders_for(ticker, side="SELL", orders=open_orders):
            if order.get("id") != b.get("exit_order_id"):
                self.cancel_order(order["id"])
        time.sleep(1.0)  # let cancelled sells release reserved shares
        qty = float(position.get("quantity", 0))
        result = self._place("market", {"ticker": ticker, "quantity": self._signed(qty, "sell")},
                             f"BRACKET EXIT SELL {qty} {ticker} ({reason})")
        b["close_reason"] = reason
        if "error" in result:
            if result.get("uncertain"):
                b["state"] = EXITING  # next cycle checks whether the position is gone
            return {"event": "error", "detail": f"exit failed ({reason}): {result['error']}"}
        b["state"], b["exit_order_id"] = EXITING, result.get("id")
        return {"event": reason, "price": position.get("currentPrice")}


# Smoke test (read only, places no orders)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    broker = Trading212Broker(paper=True)
    print("=" * 60)
    print(f"  TRADING 212 BROKER CHECK ({broker.env.upper()}, read only)")
    print("=" * 60)

    account = broker.get_account()
    if not account:
        sys.exit("Could not read the account. Check T212_API_KEY and T212_API_SECRET in config/.env")
    cash = account.get("cash") or {}
    print(f"Account {account.get('id')} ({account.get('currency')})")
    print(f"  Free cash:   {cash.get('availableToTrade')}")
    print(f"  Total value: {account.get('totalValue')}")

    positions = broker.get_positions()
    print(f"  Open positions: {len(positions)}")
    for p in positions:
        print(f"    {_position_ticker(p)}: {p.get('quantity')} @ {p.get('currentPrice')}")

    print("Loading instrument list (first run takes about a minute because of rate limits)...")
    for test_symbol in ("AAPL", "MSFT"):
        try:
            print(f"  {test_symbol}: {broker.resolve_ticker(test_symbol)}")
        except Trading212Error as exc:
            print(f"  {test_symbol}: ERROR {exc}")

    print(f"US market open now: {broker.is_market_open('AAPL')}")
    print(f"Tracked brackets: {len(broker.get_brackets())}")

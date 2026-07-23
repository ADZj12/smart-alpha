"""
smart-alpha/core/stocks/data_layer.py
Stocks Data Layer — accurate price data, watchlists, real cost modeling
Sources: Twelve Data, Alpha Vantage, Yahoo Finance (fallback chain)
Includes: REAL commission, spread, slippage models for accurate backtests
"""

import os
import time
import logging
import requests
import statistics
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass, asdict
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR, ALPHA_VANTAGE_KEY
from core.database.db import get_connection

load_dotenv("config/.env")
TWELVE_DATA_KEY = os.getenv("TWELVE_DATA_API_KEY", "")

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "stocks_data.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)


# ══════════════════════════════════════════════════════════
# WATCHLISTS — US + European + ETFs + Indices
# ══════════════════════════════════════════════════════════
WATCHLIST = {
    # ── US Mega Cap (high liquidity, tight spreads)
    "us_megacap": [
        "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA",
        "BRK.B", "JPM", "V", "JNJ", "WMT", "PG", "MA", "HD"
    ],
    # ── US Growth (higher volatility = more opportunities)
    "us_growth": [
        "PLTR", "SHOP", "SQ", "COIN", "RBLX", "U", "SNOW", "DDOG",
        "NET", "CRWD", "ZS", "MDB", "TWLO"
    ],
    # ── European Stocks (Frankfurt - DAX)
    "european": [
        "SAP.DE", "SIE.DE", "ALV.DE", "DTE.DE", "BAS.DE",
        "BMW.DE", "MBG.DE", "VOW3.DE", "ADS.DE", "BAYN.DE",
        "ASML.AS", "MC.PA", "OR.PA", "NESN.SW", "NOVN.SW"
    ],
    # ── Major ETFs (lowest spread, best for testing)
    "etfs": [
        "SPY", "QQQ", "DIA", "IWM", "VTI", "VOO",
        "EFA", "EEM", "GLD", "SLV", "USO", "TLT",
        "XLK", "XLF", "XLE", "XLV", "XLI", "XLY"
    ],
    # ── Indices (for benchmarks + signals)
    "indices": [
        "^GSPC",   # S&P 500
        "^IXIC",   # NASDAQ Composite
        "^DJI",    # Dow Jones
        "^RUT",    # Russell 2000
        "^VIX",    # Volatility Index
        "^GDAXI",  # German DAX
        "^FTSE",   # FTSE 100
        "^N225",   # Nikkei 225
    ],
    # ── Leveraged ETFs (3x — high risk/reward)
    "leveraged": [
        "TQQQ", "SQQQ",   # 3x NASDAQ long/short
        "UPRO", "SPXU",   # 3x S&P long/short
        "SOXL", "SOXS",   # 3x semiconductor long/short
        "TNA", "TZA",     # 3x Russell 2000 long/short
    ],
}

ALL_SYMBOLS = list({s for cat in WATCHLIST.values() for s in cat})


# ══════════════════════════════════════════════════════════
# REAL COST MODEL — Critical for accurate backtesting
# These are REAL retail trader costs, not optimistic estimates
# ══════════════════════════════════════════════════════════
@dataclass
class RealCosts:
    """
    Realistic cost model for retail US stock trading.
    Based on Interactive Brokers + Trade Republic + DEGIRO rates.
    """
    # Commissions (per trade, per side)
    commission_us_stock: float = 0.0          # $0 at most US brokers
    commission_eu_stock: float = 1.00         # ~€1 at Trade Republic/DEGIRO
    commission_etf: float = 0.0               # Free at most brokers
    commission_per_share_min: float = 0.0035  # IBKR Pro: $0.0035/share
    commission_min: float = 0.35              # IBKR minimum

    # Spread costs (typical bid-ask spread as % of price)
    spread_megacap: float = 0.0001    # 0.01% (AAPL, MSFT)
    spread_midcap: float = 0.0005     # 0.05%
    spread_smallcap: float = 0.002    # 0.20%
    spread_etf: float = 0.0001        # 0.01%
    spread_european: float = 0.0008   # 0.08% (wider than US)

    # Slippage (price move during execution)
    slippage_market: float = 0.0005   # 0.05% market orders
    slippage_limit: float = 0.0       # 0% if filled

    # Taxes (Germany — your location)
    tax_capital_gains_de: float = 0.26375  # 26.375% German Abgeltungsteuer
    tax_threshold_de: float = 1000.0       # First €1000/year tax-free

    # Currency conversion (if trading USD from EUR account)
    fx_spread_eur_usd: float = 0.0015      # 0.15% FX spread

    def total_cost_per_trade(self, symbol: str, price: float,
                              shares: int, order_type: str = "market") -> dict:
        """Calculate REAL total cost for a single trade."""
        notional = price * shares

        # Commission
        if symbol.endswith((".DE", ".AS", ".PA", ".SW", ".L")):
            commission = self.commission_eu_stock
            spread = self.spread_european
        elif symbol in WATCHLIST["etfs"]:
            commission = self.commission_etf
            spread = self.spread_etf
        elif symbol in WATCHLIST["us_megacap"]:
            commission = max(
                self.commission_per_share_min * shares,
                self.commission_min
            )
            spread = self.spread_megacap
        else:
            commission = max(
                self.commission_per_share_min * shares,
                self.commission_min
            )
            spread = self.spread_midcap

        # Spread cost (you pay half spread on entry, half on exit)
        spread_cost = notional * (spread / 2)

        # Slippage
        slippage_cost = notional * (
            self.slippage_market if order_type == "market"
            else self.slippage_limit
        )

        total = commission + spread_cost + slippage_cost

        return {
            "notional": round(notional, 2),
            "commission": round(commission, 4),
            "spread_cost": round(spread_cost, 4),
            "slippage_cost": round(slippage_cost, 4),
            "total_cost": round(total, 4),
            "cost_pct": round((total / notional) * 100, 4)
        }

    def round_trip_cost_pct(self, symbol: str, price: float,
                             shares: int) -> float:
        """Total round-trip cost as % of trade value (entry + exit)."""
        single = self.total_cost_per_trade(symbol, price, shares)
        return round(single["cost_pct"] * 2, 4)


# Global instance
COSTS = RealCosts()


# ══════════════════════════════════════════════════════════
# DATA FETCHING — Fallback chain: Twelve Data → Yahoo → AV
# ══════════════════════════════════════════════════════════
def get_price(symbol: str) -> float | None:
    """Get current price with fallback chain."""
    # Try Twelve Data first (best free tier)
    if TWELVE_DATA_KEY:
        try:
            r = requests.get("https://api.twelvedata.com/price",
                             params={"symbol": symbol,
                                     "apikey": TWELVE_DATA_KEY},
                             timeout=5)
            data = r.json()
            if "price" in data:
                return float(data["price"])
        except Exception as e:
            logger.warning(f"Twelve Data failed for {symbol}: {e}")

    # Fallback to Yahoo Finance (free, no key)
    try:
        r = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"interval": "1d", "range": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5
        )
        data = r.json()
        return data["chart"]["result"][0]["meta"]["regularMarketPrice"]
    except Exception as e:
        logger.warning(f"Yahoo failed for {symbol}: {e}")

    return None


def get_historical(symbol: str, period: str = "3mo",
                    interval: str = "1d") -> list:
    """
    Get historical OHLCV data.
    period: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, max
    interval: 1m, 5m, 15m, 30m, 1h, 1d, 1wk, 1mo
    """
    try:
        r = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"interval": interval, "range": period},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10
        )
        data = r.json()
        result = data["chart"]["result"][0]
        timestamps = result["timestamp"]
        ohlc = result["indicators"]["quote"][0]
        return [
            {
                "timestamp": ts,
                "datetime": datetime.fromtimestamp(ts).isoformat(),
                "open": ohlc["open"][i],
                "high": ohlc["high"][i],
                "low": ohlc["low"][i],
                "close": ohlc["close"][i],
                "volume": ohlc["volume"][i]
            }
            for i, ts in enumerate(timestamps)
            if ohlc["close"][i] is not None
        ]
    except Exception as e:
        logger.error(f"get_historical {symbol}: {e}")
        return []


def get_intraday(symbol: str, interval: str = "5m") -> list:
    """Get intraday data for day trading strategies."""
    return get_historical(symbol, period="5d", interval=interval)


def get_multiple_prices(symbols: list) -> dict:
    """Batch fetch prices for many symbols."""
    prices = {}
    for sym in symbols:
        p = get_price(sym)
        if p:
            prices[sym] = p
        time.sleep(0.1)  # rate limit
    return prices


# ══════════════════════════════════════════════════════════
# TECHNICAL INDICATORS — Pure Python (no TA-Lib needed)
# ══════════════════════════════════════════════════════════
def sma(prices: list, period: int) -> list:
    """Simple Moving Average."""
    if len(prices) < period:
        return []
    return [
        sum(prices[i - period + 1:i + 1]) / period
        for i in range(period - 1, len(prices))
    ]


def ema(prices: list, period: int) -> list:
    """Exponential Moving Average."""
    if len(prices) < period:
        return []
    multiplier = 2 / (period + 1)
    ema_values = [sum(prices[:period]) / period]
    for price in prices[period:]:
        ema_values.append((price - ema_values[-1]) * multiplier + ema_values[-1])
    return ema_values


def rsi(prices: list, period: int = 14) -> list:
    """Relative Strength Index."""
    if len(prices) < period + 1:
        return []
    deltas = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
    gains = [d if d > 0 else 0 for d in deltas]
    losses = [-d if d < 0 else 0 for d in deltas]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    rsi_values = []
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            rsi_values.append(100)
        else:
            rs = avg_gain / avg_loss
            rsi_values.append(100 - (100 / (1 + rs)))
    return rsi_values


def macd(prices: list, fast: int = 12, slow: int = 26,
         signal: int = 9) -> dict:
    """MACD — Moving Average Convergence Divergence."""
    ema_fast = ema(prices, fast)
    ema_slow = ema(prices, slow)
    if not ema_fast or not ema_slow:
        return {"macd": [], "signal": [], "histogram": []}

    # Align lengths
    diff = len(ema_fast) - len(ema_slow)
    if diff > 0:
        ema_fast = ema_fast[diff:]
    elif diff < 0:
        ema_slow = ema_slow[-diff:]

    macd_line = [f - s for f, s in zip(ema_fast, ema_slow)]
    signal_line = ema(macd_line, signal)
    histogram = [m - s for m, s in zip(macd_line[-len(signal_line):], signal_line)]

    return {
        "macd": macd_line,
        "signal": signal_line,
        "histogram": histogram
    }


def bollinger_bands(prices: list, period: int = 20,
                     std_dev: float = 2.0) -> dict:
    """Bollinger Bands — volatility envelopes."""
    if len(prices) < period:
        return {"middle": [], "upper": [], "lower": []}
    middle = sma(prices, period)
    upper, lower = [], []
    for i in range(period - 1, len(prices)):
        window = prices[i - period + 1:i + 1]
        std = statistics.stdev(window)
        m = middle[i - period + 1]
        upper.append(m + std_dev * std)
        lower.append(m - std_dev * std)
    return {"middle": middle, "upper": upper, "lower": lower}


def atr(highs: list, lows: list, closes: list, period: int = 14) -> list:
    """Average True Range — volatility measure for stop losses."""
    if len(closes) < 2:
        return []
    true_ranges = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1])
        )
        true_ranges.append(tr)
    if len(true_ranges) < period:
        return []
    return sma(true_ranges, period)


def volume_profile(volumes: list, prices: list,
                    bins: int = 10) -> dict:
    """Volume profile — where most trading happens."""
    if not volumes or not prices:
        return {}
    min_p, max_p = min(prices), max(prices)
    if min_p == max_p:
        return {}
    bin_size = (max_p - min_p) / bins
    profile = {i: 0 for i in range(bins)}
    for p, v in zip(prices, volumes):
        idx = min(int((p - min_p) / bin_size), bins - 1)
        profile[idx] += v
    return {
        f"{min_p + i * bin_size:.2f}-{min_p + (i + 1) * bin_size:.2f}": v
        for i, v in profile.items()
    }


# ══════════════════════════════════════════════════════════
# STORE PRICE DATA
# ══════════════════════════════════════════════════════════
def store_price(symbol: str, price: float, asset_type: str = "stock"):
    """Store a single price snapshot."""
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO market_prices (symbol, asset_type, price, fetched_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        """, (symbol, asset_type, price))
        conn.commit()
    except Exception as e:
        logger.error(f"store_price {symbol}: {e}")
    finally:
        conn.close()


def sync_watchlist(category: str = None) -> dict:
    """Sync prices for entire watchlist."""
    if category and category in WATCHLIST:
        symbols = WATCHLIST[category]
    else:
        symbols = ALL_SYMBOLS

    print(f"📈 Syncing {len(symbols)} symbols...")
    prices = get_multiple_prices(symbols)
    for sym, price in prices.items():
        asset_type = "etf" if sym in WATCHLIST["etfs"] else \
                      "index" if sym in WATCHLIST["indices"] else "stock"
        store_price(sym, price, asset_type)
    print(f"  ✅ Synced {len(prices)} symbols")
    return prices


if __name__ == "__main__":
    print("=" * 60)
    print("  STOCKS DATA LAYER — Realistic Cost Model")
    print("=" * 60)

    # Test cost calculation
    print("\n📊 REAL TRADING COSTS (per round-trip):")
    print("-" * 60)
    test_trades = [
        ("AAPL", 175.0, 100, "US Mega Cap"),
        ("SPY", 580.0, 50, "ETF"),
        ("SAP.DE", 200.0, 50, "European Stock"),
        ("PLTR", 25.0, 200, "US Growth"),
    ]
    for symbol, price, shares, label in test_trades:
        cost = COSTS.total_cost_per_trade(symbol, price, shares)
        rt_pct = COSTS.round_trip_cost_pct(symbol, price, shares)
        print(f"\n  {label}: {symbol} @ ${price} x {shares} shares")
        print(f"    Notional: ${cost['notional']}")
        print(f"    Commission: ${cost['commission']}")
        print(f"    Spread: ${cost['spread_cost']}")
        print(f"    Slippage: ${cost['slippage_cost']}")
        print(f"    TOTAL one-way: ${cost['total_cost']} ({cost['cost_pct']}%)")
        print(f"    ROUND-TRIP: {rt_pct}% — strategy must beat this!")

    print("\n" + "=" * 60)
    print(f"Watchlist size: {len(ALL_SYMBOLS)} symbols across "
          f"{len(WATCHLIST)} categories")

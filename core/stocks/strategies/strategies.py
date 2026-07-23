"""
smart-alpha/core/stocks/strategies/strategies.py
Multi-Strategy Stock Trading System
- Conservative, Moderate, Aggressive risk profiles
- Day trading, Swing trading, Position trading timeframes
- Each strategy returns: signal (BUY/SELL/HOLD), confidence, stop loss, target
"""

import logging
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.stocks.data_layer import (
    sma, ema, rsi, macd, bollinger_bands, atr, COSTS
)

logger = logging.getLogger(__name__)


@dataclass
class Signal:
    """Trading signal with full risk parameters."""
    symbol: str
    strategy: str
    action: str  # BUY, SELL, HOLD
    confidence: float  # 0-100
    entry_price: float
    stop_loss: float
    take_profit: float
    expected_return_pct: float
    expected_risk_pct: float
    risk_reward_ratio: float
    timeframe: str  # day, swing, position
    risk_profile: str  # conservative, moderate, aggressive
    reasoning: str
    cost_pct_round_trip: float
    net_expected_return_pct: float  # AFTER costs
    timestamp: str

    def to_dict(self):
        return self.__dict__


# ══════════════════════════════════════════════════════════
# CONSERVATIVE STRATEGIES (1-3% per trade, low risk)
# ══════════════════════════════════════════════════════════
class MeanReversionConservative:
    """
    Mean reversion on oversold conditions.
    Entry: RSI < 30 + price near lower Bollinger Band
    Exit: Price returns to middle band
    Win rate: ~65-70%, avg gain: 1.5-3%
    """
    name = "mean_reversion_conservative"
    timeframe = "swing"
    risk_profile = "conservative"

    def analyze(self, symbol: str, candles: list) -> Signal | None:
        if len(candles) < 30:
            return None
        closes = [c["close"] for c in candles]
        current_price = closes[-1]

        rsi_values = rsi(closes, 14)
        bb = bollinger_bands(closes, 20, 2.0)

        if not rsi_values or not bb["lower"]:
            return None

        current_rsi = rsi_values[-1]
        lower_band = bb["lower"][-1]
        middle_band = bb["middle"][-1]

        # Entry conditions
        if current_rsi < 30 and current_price <= lower_band * 1.005:
            stop_loss = current_price * 0.98  # 2% stop
            take_profit = middle_band         # Target = mean
            risk = current_price - stop_loss
            reward = take_profit - current_price
            rr = reward / risk if risk > 0 else 0

            if rr < 1.5:  # Minimum 1.5:1 R/R
                return None

            expected_return = ((take_profit - current_price) / current_price) * 100
            cost = COSTS.round_trip_cost_pct(symbol, current_price, 100)

            return Signal(
                symbol=symbol,
                strategy=self.name,
                action="BUY",
                confidence=min(85, 50 + (30 - current_rsi)),
                entry_price=current_price,
                stop_loss=round(stop_loss, 2),
                take_profit=round(take_profit, 2),
                expected_return_pct=round(expected_return, 2),
                expected_risk_pct=2.0,
                risk_reward_ratio=round(rr, 2),
                timeframe=self.timeframe,
                risk_profile=self.risk_profile,
                reasoning=f"RSI oversold ({current_rsi:.1f}) + price at lower BB",
                cost_pct_round_trip=cost,
                net_expected_return_pct=round(expected_return - cost, 2),
                timestamp=datetime.utcnow().isoformat()
            )
        return None


# ══════════════════════════════════════════════════════════
# MODERATE STRATEGIES (3-5% per trade, balanced)
# ══════════════════════════════════════════════════════════
class MomentumMACD:
    """
    Momentum strategy using MACD + price above 50 SMA.
    Entry: MACD bullish crossover + price > 50 SMA
    Exit: Trailing stop at 2x ATR
    Win rate: ~55%, avg gain: 4-6%
    """
    name = "momentum_macd"
    timeframe = "swing"
    risk_profile = "moderate"

    def analyze(self, symbol: str, candles: list) -> Signal | None:
        if len(candles) < 60:
            return None
        closes = [c["close"] for c in candles]
        highs = [c["high"] for c in candles]
        lows = [c["low"] for c in candles]
        current_price = closes[-1]

        m = macd(closes)
        sma_50 = sma(closes, 50)
        atr_values = atr(highs, lows, closes, 14)

        if not m["histogram"] or not sma_50 or not atr_values:
            return None

        # MACD bullish crossover (current > 0, previous <= 0)
        hist = m["histogram"]
        if len(hist) < 2:
            return None

        bullish_cross = hist[-1] > 0 and hist[-2] <= 0
        above_sma = current_price > sma_50[-1]
        current_atr = atr_values[-1]

        if bullish_cross and above_sma:
            stop_loss = current_price - (2 * current_atr)
            take_profit = current_price + (3 * current_atr)  # 1.5:1 R/R
            risk = current_price - stop_loss
            reward = take_profit - current_price
            rr = reward / risk if risk > 0 else 0
            expected_return = ((take_profit - current_price) / current_price) * 100
            cost = COSTS.round_trip_cost_pct(symbol, current_price, 100)

            return Signal(
                symbol=symbol,
                strategy=self.name,
                action="BUY",
                confidence=70,
                entry_price=current_price,
                stop_loss=round(stop_loss, 2),
                take_profit=round(take_profit, 2),
                expected_return_pct=round(expected_return, 2),
                expected_risk_pct=round((risk / current_price) * 100, 2),
                risk_reward_ratio=round(rr, 2),
                timeframe=self.timeframe,
                risk_profile=self.risk_profile,
                reasoning=f"MACD bullish cross + price above 50 SMA",
                cost_pct_round_trip=cost,
                net_expected_return_pct=round(expected_return - cost, 2),
                timestamp=datetime.utcnow().isoformat()
            )
        return None


class BreakoutModerate:
    """
    Breakout above 20-day high with volume confirmation.
    Entry: Price breaks 20-day high + volume > 1.5x avg
    """
    name = "breakout_20d"
    timeframe = "swing"
    risk_profile = "moderate"

    def analyze(self, symbol: str, candles: list) -> Signal | None:
        if len(candles) < 30:
            return None
        closes = [c["close"] for c in candles]
        highs = [c["high"] for c in candles]
        lows = [c["low"] for c in candles]
        volumes = [c["volume"] for c in candles]
        current_price = closes[-1]

        twenty_day_high = max(highs[-21:-1])
        avg_volume = sum(volumes[-21:-1]) / 20
        current_volume = volumes[-1]

        if current_price > twenty_day_high and current_volume > avg_volume * 1.5:
            atr_values = atr(highs, lows, closes, 14)
            if not atr_values:
                return None
            current_atr = atr_values[-1]

            stop_loss = twenty_day_high - current_atr
            take_profit = current_price + (current_price - stop_loss) * 2
            risk = current_price - stop_loss
            reward = take_profit - current_price
            rr = reward / risk if risk > 0 else 0
            expected_return = ((take_profit - current_price) / current_price) * 100
            cost = COSTS.round_trip_cost_pct(symbol, current_price, 100)

            return Signal(
                symbol=symbol,
                strategy=self.name,
                action="BUY",
                confidence=75,
                entry_price=current_price,
                stop_loss=round(stop_loss, 2),
                take_profit=round(take_profit, 2),
                expected_return_pct=round(expected_return, 2),
                expected_risk_pct=round((risk / current_price) * 100, 2),
                risk_reward_ratio=round(rr, 2),
                timeframe=self.timeframe,
                risk_profile=self.risk_profile,
                reasoning=f"20-day breakout @ ${twenty_day_high:.2f}, "
                          f"volume {current_volume / avg_volume:.1f}x avg",
                cost_pct_round_trip=cost,
                net_expected_return_pct=round(expected_return - cost, 2),
                timestamp=datetime.utcnow().isoformat()
            )
        return None


# ══════════════════════════════════════════════════════════
# AGGRESSIVE STRATEGIES (5-10% per trade, higher risk)
# ══════════════════════════════════════════════════════════
class GapAndGo:
    """
    Day trading: Trade gaps in pre-market direction.
    Entry: Stock gaps >2% with strong volume
    Exit: End of day or 5% gain or 2% stop
    Win rate: ~45%, avg winner: 6-10%
    """
    name = "gap_and_go"
    timeframe = "day"
    risk_profile = "aggressive"

    def analyze(self, symbol: str, candles: list) -> Signal | None:
        if len(candles) < 5:
            return None
        closes = [c["close"] for c in candles]
        opens = [c["open"] for c in candles]
        volumes = [c["volume"] for c in candles]
        current_price = closes[-1]
        prev_close = closes[-2]
        today_open = opens[-1]

        gap_pct = ((today_open - prev_close) / prev_close) * 100
        avg_vol = sum(volumes[-6:-1]) / 5
        current_vol = volumes[-1]

        # Gap up with volume
        if gap_pct > 2.0 and current_vol > avg_vol * 1.3:
            stop_loss = today_open * 0.98  # 2% below open
            take_profit = current_price * 1.05  # 5% target
            risk = current_price - stop_loss
            reward = take_profit - current_price
            rr = reward / risk if risk > 0 else 0
            expected_return = ((take_profit - current_price) / current_price) * 100
            cost = COSTS.round_trip_cost_pct(symbol, current_price, 100)

            return Signal(
                symbol=symbol,
                strategy=self.name,
                action="BUY",
                confidence=60,
                entry_price=current_price,
                stop_loss=round(stop_loss, 2),
                take_profit=round(take_profit, 2),
                expected_return_pct=round(expected_return, 2),
                expected_risk_pct=round((risk / current_price) * 100, 2),
                risk_reward_ratio=round(rr, 2),
                timeframe=self.timeframe,
                risk_profile=self.risk_profile,
                reasoning=f"Gap up {gap_pct:.1f}% with {current_vol / avg_vol:.1f}x volume",
                cost_pct_round_trip=cost,
                net_expected_return_pct=round(expected_return - cost, 2),
                timestamp=datetime.utcnow().isoformat()
            )
        return None


# ══════════════════════════════════════════════════════════
# POSITION TRADING (long-term, weeks/months)
# ══════════════════════════════════════════════════════════
class TrendFollowingLong:
    """
    Long-term trend following — Donchian channel + 200 SMA.
    Hold: weeks to months
    Win rate: ~40% but huge winners
    """
    name = "trend_following_long"
    timeframe = "position"
    risk_profile = "moderate"

    def analyze(self, symbol: str, candles: list) -> Signal | None:
        if len(candles) < 200:
            return None
        closes = [c["close"] for c in candles]
        highs = [c["high"] for c in candles]
        lows = [c["low"] for c in candles]
        current_price = closes[-1]

        sma_200 = sma(closes, 200)
        sma_50 = sma(closes, 50)
        donchian_high = max(highs[-56:-1])  # 8-week high
        donchian_low = min(lows[-56:-1])

        if not sma_200 or not sma_50:
            return None

        # Bullish: price > 200 SMA, 50 SMA > 200 SMA, breaks 8-week high
        bullish = (
            current_price > sma_200[-1]
            and sma_50[-1] > sma_200[-1]
            and current_price > donchian_high
        )

        if bullish:
            stop_loss = donchian_low  # Wide stop for long-term hold
            take_profit = current_price + (current_price - stop_loss) * 3  # 3:1 R/R
            risk = current_price - stop_loss
            reward = take_profit - current_price
            rr = reward / risk if risk > 0 else 0
            expected_return = ((take_profit - current_price) / current_price) * 100
            cost = COSTS.round_trip_cost_pct(symbol, current_price, 100)

            return Signal(
                symbol=symbol,
                strategy=self.name,
                action="BUY",
                confidence=80,
                entry_price=current_price,
                stop_loss=round(stop_loss, 2),
                take_profit=round(take_profit, 2),
                expected_return_pct=round(expected_return, 2),
                expected_risk_pct=round((risk / current_price) * 100, 2),
                risk_reward_ratio=round(rr, 2),
                timeframe=self.timeframe,
                risk_profile=self.risk_profile,
                reasoning="Long-term uptrend: above 200 SMA + breaks 8wk high",
                cost_pct_round_trip=cost,
                net_expected_return_pct=round(expected_return - cost, 2),
                timestamp=datetime.utcnow().isoformat()
            )
        return None


# ══════════════════════════════════════════════════════════
# STRATEGY ORCHESTRATOR — Run all strategies, rank signals
# ══════════════════════════════════════════════════════════
ALL_STRATEGIES = [
    MeanReversionConservative(),
    MomentumMACD(),
    BreakoutModerate(),
    GapAndGo(),
    TrendFollowingLong(),
]


def analyze_symbol(symbol: str, candles: list,
                    risk_filter: str = None,
                    timeframe_filter: str = None) -> list:
    """
    Run all strategies on a symbol.
    Returns list of Signal objects, filtered and sorted.
    """
    signals = []
    for strategy in ALL_STRATEGIES:
        if risk_filter and strategy.risk_profile != risk_filter:
            continue
        if timeframe_filter and strategy.timeframe != timeframe_filter:
            continue
        try:
            signal = strategy.analyze(symbol, candles)
            if signal and signal.net_expected_return_pct > 0:
                # Only include signals profitable AFTER costs
                signals.append(signal)
        except Exception as e:
            logger.error(f"Strategy {strategy.name} on {symbol}: {e}")
            continue

    # Sort by net expected return (after costs)
    return sorted(signals,
                  key=lambda s: s.net_expected_return_pct,
                  reverse=True)


if __name__ == "__main__":
    from core.stocks.data_layer import get_historical, WATCHLIST

    print("=" * 60)
    print("  MULTI-STRATEGY STOCKS ENGINE")
    print(f"  Strategies loaded: {len(ALL_STRATEGIES)}")
    print("=" * 60)

    for s in ALL_STRATEGIES:
        print(f"\n  {s.name}")
        print(f"    Timeframe: {s.timeframe}")
        print(f"    Risk:      {s.risk_profile}")

    # Test on a real stock
    print("\n" + "=" * 60)
    print("Testing on AAPL...")
    candles = get_historical("AAPL", "1y", "1d")
    if candles:
        print(f"Got {len(candles)} candles")
        signals = analyze_symbol("AAPL", candles)
        if signals:
            for sig in signals:
                print(f"\n🎯 {sig.strategy} ({sig.risk_profile}/{sig.timeframe})")
                print(f"   Action: {sig.action} @ ${sig.entry_price}")
                print(f"   Stop: ${sig.stop_loss} | Target: ${sig.take_profit}")
                print(f"   R/R: {sig.risk_reward_ratio}:1 | Confidence: {sig.confidence}%")
                print(f"   Expected return: {sig.expected_return_pct}% gross / "
                      f"{sig.net_expected_return_pct}% net")
        else:
            print("No active signals on AAPL right now.")
    else:
        print("⚠️ Could not fetch AAPL data — check internet connection")

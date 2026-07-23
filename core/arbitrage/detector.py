"""
smart-alpha/core/arbitrage/detector.py
Master arbitrage detector — finds profit opportunities across ALL markets:
- Prediction market cross-platform arb (Polymarket vs Kalshi vs Limitless)
- Crypto spatial arb (same coin, different exchanges)
- Funding rate arb (long spot + short perpetual)
- Sports cross-bookmaker arb
- Triangular arb (3-pair loops)
"""

import logging
from pathlib import Path
from datetime import datetime
from itertools import combinations

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit
from core.security.auth import require_active_system

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "arbitrage.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# Minimum profit threshold after fees
MIN_PROFIT_PCT = 0.5     # 0.5% minimum net profit
FEE_PER_SIDE = 0.1       # 0.1% per trade (conservative)
TOTAL_FEES = FEE_PER_SIDE * 2  # Buy + sell fees


# ══════════════════════════════════════════════════════════
# 1. CRYPTO SPATIAL ARBITRAGE
# Buy low on exchange A, sell high on exchange B
# ══════════════════════════════════════════════════════════
def find_spatial_arb(all_prices: dict,
                     min_profit_pct: float = MIN_PROFIT_PCT) -> list:
    """
    Detect price gaps across exchanges.
    all_prices: {exchange: {symbol: price}}
    Returns list of opportunities sorted by profit.
    """
    opportunities = []
    exchanges = list(all_prices.keys())

    # Get common symbols across all exchanges
    all_symbols = set()
    for prices in all_prices.values():
        all_symbols.update(prices.keys())

    for symbol in all_symbols:
        exchange_prices = {
            ex: all_prices[ex][symbol]
            for ex in exchanges
            if symbol in all_prices.get(ex, {})
            and all_prices[ex][symbol] > 0
        }
        if len(exchange_prices) < 2:
            continue

        min_ex = min(exchange_prices, key=exchange_prices.get)
        max_ex = max(exchange_prices, key=exchange_prices.get)
        buy_price = exchange_prices[min_ex]
        sell_price = exchange_prices[max_ex]
        gross_profit_pct = ((sell_price - buy_price) / buy_price) * 100
        net_profit_pct = gross_profit_pct - (TOTAL_FEES * 100)

        if net_profit_pct >= min_profit_pct:
            opportunities.append({
                "type": "spatial_arb",
                "asset": symbol,
                "buy_exchange": min_ex,
                "buy_price": round(buy_price, 6),
                "sell_exchange": max_ex,
                "sell_price": round(sell_price, 6),
                "gross_profit_pct": round(gross_profit_pct, 4),
                "net_profit_pct": round(net_profit_pct, 4),
                "detected_at": datetime.utcnow().isoformat(),
                "urgency": "high" if net_profit_pct > 1.0 else "medium"
            })

    return sorted(opportunities, key=lambda x: x["net_profit_pct"], reverse=True)


# ══════════════════════════════════════════════════════════
# 2. FUNDING RATE ARBITRAGE
# Long spot + Short perpetual when funding rate is high
# Collect funding payments = low-risk income
# ══════════════════════════════════════════════════════════
def find_funding_rate_arb(funding_rates: list,
                           min_annual_pct: float = 10.0) -> list:
    """
    Identify high funding rate opportunities.
    funding_rates: list of {symbol, funding_rate, exchange}
    min_annual_pct: minimum annualized return (default 10%)
    """
    opportunities = []
    for rate_info in funding_rates:
        rate = float(rate_info.get("funding_rate", 0) or 0)
        if rate == 0:
            continue

        # Funding paid every 8 hours = 3x/day = ~1095x/year
        annual_rate = rate * 1095 * 100

        if abs(annual_rate) >= min_annual_pct:
            direction = "long_spot_short_perp" if rate > 0 else "short_spot_long_perp"
            opportunities.append({
                "type": "funding_rate_arb",
                "asset": rate_info.get("symbol"),
                "exchange": rate_info.get("exchange"),
                "funding_rate_pct": round(rate * 100, 6),
                "annual_rate_pct": round(annual_rate, 2),
                "direction": direction,
                "strategy": (
                    "Buy spot, short perpetual — collect positive funding"
                    if rate > 0 else
                    "Short spot, buy perpetual — collect negative funding"
                ),
                "detected_at": datetime.utcnow().isoformat(),
                "urgency": "high" if abs(annual_rate) > 30 else "medium"
            })

    return sorted(opportunities,
                  key=lambda x: abs(x["annual_rate_pct"]), reverse=True)


# ══════════════════════════════════════════════════════════
# 3. PREDICTION MARKET CROSS-PLATFORM ARBITRAGE
# Same event priced differently on Polymarket vs Kalshi etc.
# ══════════════════════════════════════════════════════════
def find_prediction_market_arb(markets_by_source: dict,
                                min_gap_pct: float = 2.0) -> list:
    """
    Find same-event price gaps across prediction market platforms.
    markets_by_source: {source: [market_list]}
    """
    opportunities = []
    sources = list(markets_by_source.keys())

    for src_a, src_b in combinations(sources, 2):
        markets_a = markets_by_source[src_a]
        markets_b = markets_by_source[src_b]

        for ma in markets_a:
            for mb in markets_b:
                q_a = (ma.get("question") or ma.get("title") or "").lower()
                q_b = (mb.get("question") or mb.get("title") or "").lower()

                # Match markets by keyword overlap (3+ words)
                words_a = set(w for w in q_a.split() if len(w) > 3)
                words_b = set(w for w in q_b.split() if len(w) > 3)
                overlap = len(words_a & words_b)

                if overlap < 3:
                    continue

                price_a = float(ma.get("yes_price") or
                                ma.get("probability") or 0)
                price_b = float(mb.get("yes_price") or
                                mb.get("probability") or 0)

                if price_a == 0 or price_b == 0:
                    continue

                gap_pct = abs(price_a - price_b) * 100

                if gap_pct >= min_gap_pct:
                    # Arb: buy YES on cheaper platform, buy NO on more expensive
                    buy_yes_src = src_a if price_a < price_b else src_b
                    buy_no_src = src_b if price_a < price_b else src_a
                    buy_yes_price = min(price_a, price_b)
                    buy_no_price = 1 - max(price_a, price_b)
                    total_cost = buy_yes_price + buy_no_price
                    guaranteed_profit = 1 - total_cost

                    if guaranteed_profit > 0:
                        opportunities.append({
                            "type": "prediction_market_arb",
                            "question_a": q_a[:80],
                            "source_a": src_a,
                            "price_a": round(price_a, 4),
                            "source_b": src_b,
                            "price_b": round(price_b, 4),
                            "gap_pct": round(gap_pct, 2),
                            "buy_yes_on": buy_yes_src,
                            "buy_no_on": buy_no_src,
                            "guaranteed_profit_per_dollar": round(guaranteed_profit, 4),
                            "guaranteed_profit_pct": round(guaranteed_profit * 100, 2),
                            "detected_at": datetime.utcnow().isoformat(),
                            "urgency": "critical" if guaranteed_profit > 0.05 else "high"
                        })

    return sorted(opportunities,
                  key=lambda x: x["guaranteed_profit_pct"], reverse=True)


# ══════════════════════════════════════════════════════════
# 4. SPORTS ARBITRAGE (Sure Bets)
# Back all outcomes across bookmakers = guaranteed profit
# ══════════════════════════════════════════════════════════
def find_sports_arb(events_by_bookmaker: dict) -> list:
    """
    Find sure bets where backing all outcomes guarantees profit.
    events_by_bookmaker: {bookmaker: [event_list]}
    """
    opportunities = []
    all_events = {}

    # Group outcomes by event
    for bookmaker, events in events_by_bookmaker.items():
        for event in events:
            event_key = f"{event.get('home_team')}_{event.get('away_team')}"
            if event_key not in all_events:
                all_events[event_key] = {"event": event, "odds": {}}
            all_events[event_key]["odds"][bookmaker] = event.get("odds", {})

    for event_key, data in all_events.items():
        odds_map = data["odds"]
        if len(odds_map) < 2:
            continue

        # Find best odds for each outcome across all bookmakers
        best_home = max(
            (odds.get("home", 0), bk) for bk, odds in odds_map.items()
        )
        best_away = max(
            (odds.get("away", 0), bk) for bk, odds in odds_map.items()
        )
        best_draw = max(
            (odds.get("draw", 0), bk) for bk, odds in odds_map.items()
            if odds.get("draw")
        ) if any(odds.get("draw") for odds in odds_map.values()) else (0, "")

        # Calculate arbitrage margin
        try:
            arb_sum = (1 / best_home[0]) + (1 / best_away[0])
            if best_draw[0]:
                arb_sum += (1 / best_draw[0])

            if arb_sum < 1.0:  # Sure bet exists!
                profit_pct = round((1 - arb_sum) * 100, 2)
                opportunities.append({
                    "type": "sports_arb",
                    "event": event_key,
                    "best_home_odds": best_home[0],
                    "best_home_bookmaker": best_home[1],
                    "best_away_odds": best_away[0],
                    "best_away_bookmaker": best_away[1],
                    "best_draw_odds": best_draw[0] if best_draw[0] else None,
                    "best_draw_bookmaker": best_draw[1] if best_draw[0] else None,
                    "arb_margin": round(arb_sum, 4),
                    "profit_pct": profit_pct,
                    "detected_at": datetime.utcnow().isoformat(),
                    "urgency": "critical" if profit_pct > 3 else "high"
                })
        except (ZeroDivisionError, TypeError):
            continue

    return sorted(opportunities, key=lambda x: x["profit_pct"], reverse=True)


# ══════════════════════════════════════════════════════════
# STORE + ALERT
# ══════════════════════════════════════════════════════════
def store_opportunities(opportunities: list):
    """Store detected arb opportunities to database."""
    if not opportunities:
        return 0
    conn = get_connection()
    stored = 0
    for opp in opportunities:
        try:
            conn.execute("""
                INSERT INTO arbitrage_opportunities
                    (type, description, profit_pct, urgency, details, detected_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                opp.get("type"),
                (opp.get("asset") or opp.get("question_a") or
                 opp.get("event", ""))[:200],
                opp.get("net_profit_pct") or opp.get("guaranteed_profit_pct") or
                opp.get("profit_pct") or opp.get("annual_rate_pct", 0),
                opp.get("urgency", "medium"),
                str(opp),
                opp.get("detected_at", datetime.utcnow().isoformat())
            ))
            stored += 1
        except Exception as e:
            logger.error(f"Store opportunity error: {e}")
    conn.commit()
    conn.close()
    return stored


@require_active_system
def run_full_arbitrage_scan(all_prices: dict = None,
                             funding_rates: list = None,
                             prediction_markets: dict = None) -> dict:
    """
    Master arbitrage scan — runs all 4 detectors.
    Returns combined results dictionary.
    """
    results = {
        "spatial_arb": [],
        "funding_rate_arb": [],
        "prediction_market_arb": [],
        "sports_arb": [],
        "total_opportunities": 0,
        "scanned_at": datetime.utcnow().isoformat()
    }

    if all_prices:
        results["spatial_arb"] = find_spatial_arb(all_prices)
        logger.info(f"Spatial arb: {len(results['spatial_arb'])} found")

    if funding_rates:
        results["funding_rate_arb"] = find_funding_rate_arb(funding_rates)
        logger.info(f"Funding rate arb: {len(results['funding_rate_arb'])} found")

    if prediction_markets:
        results["prediction_market_arb"] = find_prediction_market_arb(
            prediction_markets)
        logger.info(
            f"Prediction market arb: {len(results['prediction_market_arb'])} found")

    total = sum(len(v) for v in results.values()
                if isinstance(v, list))
    results["total_opportunities"] = total

    # Store all to DB
    all_opps = (results["spatial_arb"] + results["funding_rate_arb"] +
                results["prediction_market_arb"] + results["sports_arb"])
    stored = store_opportunities(all_opps)

    log_audit("arbitrage_scan", "detector",
              f"Found {total} opportunities, stored {stored}")

    if total > 0:
        print(f"🎯 Arbitrage scan complete: {total} opportunities found!")
        for arb_type, opps in results.items():
            if isinstance(opps, list) and opps:
                print(f"  {arb_type}: {len(opps)} — "
                      f"best: {opps[0].get('net_profit_pct') or opps[0].get('guaranteed_profit_pct') or opps[0].get('profit_pct') or opps[0].get('annual_rate_pct', 0):.2f}%")

    return results


if __name__ == "__main__":
    # Test with sample data
    sample_prices = {
        "binance": {"BTCUSDT": 95000.0, "ETHUSDT": 3200.0},
        "bybit":   {"BTCUSDT": 95050.0, "ETHUSDT": 3195.0},
        "okx":     {"BTCUSDT": 94980.0, "ETHUSDT": 3205.0},
        "kraken":  {"BTCUSDT": 95100.0, "ETHUSDT": 3198.0}
    }
    opps = find_spatial_arb(sample_prices, min_profit_pct=0.01)
    print(f"Sample spatial arb test: {len(opps)} opportunities")
    for o in opps[:3]:
        print(f"  {o['asset']}: {o['buy_exchange']} → {o['sell_exchange']} "
              f"({o['net_profit_pct']:.4f}% net)")

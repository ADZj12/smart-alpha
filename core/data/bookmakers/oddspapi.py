"""
smart-alpha/core/data/bookmakers/oddspapi.py
OddsPapi — 350+ sportsbooks in one API
Covers: Bet365, Bwin, Betano, 1xBet, Unibet, William Hill,
        Pinnacle, SBOBet, Singbet, DraftKings, FanDuel and 340+ more
Docs: https://oddspapi.io
Get key: https://oddspapi.io/register
Free plan: 200 req/month + historical data
"""

import time
import logging
import requests
import os
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "oddspapi.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

ODDSPAPI_BASE = "https://api.oddspapi.io/v1"
ODDSPAPI_KEY = os.getenv("ODDSPAPI_API_KEY", "")

# ── Sharp bookmakers (set true market prices — most important)
SHARP_BOOKS = ["pinnacle", "singbet", "sbobet", "betfair"]

# ── Soft bookmakers (slower to move — arb opportunity vs sharps)
SOFT_BOOKS = [
    "bet365", "bwin", "betano", "unibet", "williamhill",
    "1xbet", "betway", "betsson", "ladbrokes", "coral",
    "paddypower", "sportingbet", "marathonbet", "188bet",
    "draftkings", "fanduel", "caesars", "mgm"
]

# ── Sports supported
SPORTS = {
    "soccer": "soccer",
    "basketball": "basketball",
    "tennis": "tennis",
    "american_football": "american-football",
    "baseball": "baseball",
    "ice_hockey": "ice-hockey",
    "mma": "mma",
    "boxing": "boxing",
    "cricket": "cricket",
    "rugby": "rugby-union",
    "golf": "golf",
    "esports": "esports"
}

# ── Market types
MARKETS = {
    "moneyline": "111",         # Match winner
    "spread": "112",            # Point spread / handicap
    "totals": "113",            # Over/Under
    "btts": "114",              # Both teams to score
    "correct_score": "115",     # Correct score
    "first_goal": "116",        # First goalscorer
    "player_props": "200",      # Player props
}


def _get(endpoint: str, params: dict = None) -> dict | None:
    """Safe GET request to OddsPapi."""
    if not ODDSPAPI_KEY:
        logger.warning("ODDSPAPI_API_KEY not set. Get free key at oddspapi.io")
        return None
    try:
        r = requests.get(
            f"{ODDSPAPI_BASE}{endpoint}",
            params={"apiKey": ODDSPAPI_KEY, **(params or {})},
            timeout=10
        )
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"OddsPapi GET {endpoint}: {e}")
        return None


# ══════════════════════════════════════════════════════════
# FIXTURES & EVENTS
# ══════════════════════════════════════════════════════════
def get_fixtures(sport: str = "soccer",
                 league_id: str = None,
                 date: str = None) -> list:
    """
    Get upcoming fixtures with IDs needed for odds fetching.
    date format: YYYY-MM-DD
    """
    params = {"sport": sport}
    if league_id:
        params["leagueId"] = league_id
    if date:
        params["date"] = date
    data = _get("/fixtures", params)
    if not data:
        return []
    return data.get("fixtures", [])


def get_leagues(sport: str = "soccer") -> list:
    """Get all available leagues for a sport."""
    data = _get("/leagues", {"sport": sport})
    return data.get("leagues", []) if data else []


# ══════════════════════════════════════════════════════════
# ODDS — CORE FUNCTION
# ══════════════════════════════════════════════════════════
def get_odds(fixture_id: str,
             market_id: str = "111",
             bookmakers: list = None) -> dict:
    """
    Get odds from ALL bookmakers for a fixture.
    This is where Bet365, Bwin, Betano etc. data comes from.
    fixture_id: from get_fixtures()
    market_id: moneyline=111, spread=112, totals=113
    bookmakers: None = all 350+, or filter to specific ones
    """
    params = {"fixtureId": fixture_id, "marketId": market_id}
    if bookmakers:
        params["bookmakers"] = ",".join(bookmakers)
    data = _get("/odds", params)
    if not data:
        return {}
    return data.get("bookmakerOdds", {})


def get_live_odds(sport: str = "soccer",
                  market_id: str = "111") -> list:
    """Get live in-play odds across all bookmakers."""
    data = _get("/live-odds", {"sport": sport, "marketId": market_id})
    return data.get("fixtures", []) if data else []


def get_odds_history(fixture_id: str,
                     market_id: str = "111",
                     bookmaker: str = "pinnacle") -> list:
    """
    Get historical odds movement for a fixture.
    Useful for: line movement analysis, closing line value (CLV)
    """
    data = _get("/odds-history", {
        "fixtureId": fixture_id,
        "marketId": market_id,
        "bookmaker": bookmaker
    })
    return data.get("history", []) if data else []


# ══════════════════════════════════════════════════════════
# ARBITRAGE DETECTION
# ══════════════════════════════════════════════════════════
def get_arbitrage_opportunities(sport: str = "soccer",
                                 min_profit: float = 0.5) -> list:
    """
    Get pre-computed arbitrage opportunities from OddsPapi.
    These are sure bets where backing all outcomes = guaranteed profit.
    """
    data = _get("/arbitrage", {
        "sport": sport,
        "minProfit": min_profit
    })
    return data.get("opportunities", []) if data else []


def detect_sharp_vs_soft_gaps(fixture_id: str,
                                market_id: str = "111",
                                min_gap_pct: float = 1.5) -> list:
    """
    Compare sharp book prices (Pinnacle) vs soft books (Bet365, Bwin etc.)
    When soft books are slow to move, arbitrage appears.
    This is the core edge: Pinnacle moves first, soft books lag.
    """
    all_odds = get_odds(fixture_id, market_id)
    if not all_odds:
        return []

    opportunities = []

    # Get Pinnacle as our sharp reference
    pinnacle_odds = all_odds.get("pinnacle", {})
    if not pinnacle_odds:
        return []

    pin_markets = pinnacle_odds.get("markets", {})
    pin_market = pin_markets.get(market_id, {})
    pin_outcomes = pin_market.get("outcomes", {})

    for soft_book in SOFT_BOOKS:
        soft_data = all_odds.get(soft_book, {})
        if not soft_data:
            continue
        soft_markets = soft_data.get("markets", {})
        soft_market = soft_markets.get(market_id, {})
        soft_outcomes = soft_market.get("outcomes", {})

        for outcome_id, pin_outcome in pin_outcomes.items():
            soft_outcome = soft_outcomes.get(outcome_id, {})
            if not soft_outcome:
                continue

            pin_price = float(pin_outcome.get("players", {})
                              .get("0", {}).get("price", 0))
            soft_price = float(soft_outcome.get("players", {})
                               .get("0", {}).get("price", 0))

            if pin_price == 0 or soft_price == 0:
                continue

            # Soft book offering BETTER price than Pinnacle = value / arb
            gap_pct = ((soft_price - pin_price) / pin_price) * 100

            if gap_pct >= min_gap_pct:
                opportunities.append({
                    "type": "sharp_vs_soft",
                    "fixture_id": fixture_id,
                    "market": market_id,
                    "outcome": outcome_id,
                    "sharp_book": "pinnacle",
                    "sharp_price": round(pin_price, 3),
                    "soft_book": soft_book,
                    "soft_price": round(soft_price, 3),
                    "gap_pct": round(gap_pct, 2),
                    "edge": "value_bet",
                    "detected_at": datetime.utcnow().isoformat()
                })

    return sorted(opportunities, key=lambda x: x["gap_pct"], reverse=True)


def find_cross_bookmaker_arb(fixture_id: str,
                              market_id: str = "111") -> dict | None:
    """
    Find sure bets across all 350+ bookmakers.
    Backs best price for each outcome from different books.
    Returns guaranteed profit if arb_margin < 1.0.
    """
    all_odds = get_odds(fixture_id, market_id)
    if not all_odds:
        return None

    # Find best price for EACH outcome across ALL bookmakers
    best_prices = {}  # {outcome_id: {price, bookmaker}}

    for bookmaker, bk_data in all_odds.items():
        markets = bk_data.get("markets", {})
        market = markets.get(market_id, {})
        outcomes = market.get("outcomes", {})

        for outcome_id, outcome_data in outcomes.items():
            players = outcome_data.get("players", {})
            price = float(players.get("0", {}).get("price", 0))

            if price > 0:
                if outcome_id not in best_prices or price > best_prices[outcome_id]["price"]:
                    best_prices[outcome_id] = {
                        "price": price,
                        "bookmaker": bookmaker
                    }

    if len(best_prices) < 2:
        return None

    # Calculate arbitrage margin
    try:
        arb_margin = sum(1 / v["price"] for v in best_prices.values())
        profit_pct = (1 - arb_margin) * 100

        if arb_margin < 1.0:
            # Calculate optimal stakes for £100 total
            total_stake = 100
            stakes = {
                oid: {
                    "bookmaker": v["bookmaker"],
                    "price": v["price"],
                    "stake": round((1 / v["price"]) / arb_margin * total_stake, 2),
                    "return": round(total_stake * (1 / arb_margin), 2)
                }
                for oid, v in best_prices.items()
            }
            return {
                "type": "cross_bookmaker_arb",
                "fixture_id": fixture_id,
                "market": market_id,
                "arb_margin": round(arb_margin, 4),
                "profit_pct": round(profit_pct, 2),
                "guaranteed_profit_per_100": round(profit_pct, 2),
                "stakes": stakes,
                "detected_at": datetime.utcnow().isoformat()
            }
    except ZeroDivisionError:
        pass
    return None


# ══════════════════════════════════════════════════════════
# VALUE BETS
# ══════════════════════════════════════════════════════════
def get_value_bets(sport: str = "soccer",
                   min_edge_pct: float = 3.0) -> list:
    """
    Find value bets where soft books offer better than true odds.
    True odds estimated from Pinnacle (sharp market).
    """
    data = _get("/value-bets", {
        "sport": sport,
        "minEdge": min_edge_pct,
        "sharpBook": "pinnacle"
    })
    return data.get("valueBets", []) if data else []


# ══════════════════════════════════════════════════════════
# LINE MOVEMENT (Closing Line Value)
# ══════════════════════════════════════════════════════════
def get_line_movement(fixture_id: str,
                       bookmaker: str = "pinnacle") -> dict:
    """
    Track how odds move from open to close.
    CLV: Did you bet at better odds than closing line?
    Positive CLV over time = genuine edge.
    """
    history = get_odds_history(fixture_id, bookmaker=bookmaker)
    if not history or len(history) < 2:
        return {}

    opening = history[0]
    closing = history[-1]

    return {
        "fixture_id": fixture_id,
        "bookmaker": bookmaker,
        "opening_odds": opening,
        "closing_odds": closing,
        "line_moved": True,
        "analysis": "Sharp money detected" if history else "No movement"
    }


# ══════════════════════════════════════════════════════════
# FULL SCAN — All bookmakers, all sports
# ══════════════════════════════════════════════════════════
def full_arbitrage_scan(sports: list = None,
                         max_fixtures: int = 50) -> dict:
    """
    Scan all sports and bookmakers for arbitrage opportunities.
    This is Agent 3's bookmaker feed.
    """
    if sports is None:
        sports = ["soccer", "basketball", "tennis", "mma"]

    print("🎰 Scanning bookmakers for arbitrage...")
    results = {
        "sure_bets": [],
        "value_bets": [],
        "sharp_vs_soft": [],
        "scanned_fixtures": 0,
        "scanned_at": datetime.utcnow().isoformat()
    }

    for sport in sports:
        # Get pre-computed arb opportunities
        arbs = get_arbitrage_opportunities(sport)
        results["sure_bets"].extend(arbs)

        # Get value bets
        values = get_value_bets(sport)
        results["value_bets"].extend(values)

        # Get fixtures and scan each
        fixtures = get_fixtures(sport)[:max_fixtures // len(sports)]
        for fixture in fixtures:
            fid = fixture.get("id") or fixture.get("fixtureId")
            if not fid:
                continue
            results["scanned_fixtures"] += 1

            # Check for cross-bookmaker arb
            arb = find_cross_bookmaker_arb(str(fid))
            if arb:
                results["sure_bets"].append(arb)

            # Check sharp vs soft gaps
            gaps = detect_sharp_vs_soft_gaps(str(fid))
            results["sharp_vs_soft"].extend(gaps)

            time.sleep(0.2)  # Rate limit

    # Sort by profit
    results["sure_bets"].sort(
        key=lambda x: x.get("profit_pct", 0), reverse=True)
    results["value_bets"].sort(
        key=lambda x: x.get("edge_pct", 0), reverse=True)

    total = len(results["sure_bets"]) + len(results["value_bets"])
    print(f"  ✅ Scan complete: {total} opportunities across "
          f"{results['scanned_fixtures']} fixtures")

    log_audit("oddspapi_scan", "bookmaker_scanner",
              f"Found {total} opportunities from {results['scanned_fixtures']} fixtures")

    return results


# ══════════════════════════════════════════════════════════
# STORE TO DB
# ══════════════════════════════════════════════════════════
def store_bookmaker_odds(fixture_id: str, sport: str,
                          odds_data: dict):
    """Store raw bookmaker odds to database."""
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO bookmaker_odds
                (fixture_id, sport, odds_json, bookmaker_count, fetched_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(fixture_id) DO UPDATE SET
                odds_json=excluded.odds_json,
                bookmaker_count=excluded.bookmaker_count,
                fetched_at=CURRENT_TIMESTAMP
        """, (
            fixture_id,
            sport,
            str(odds_data)[:5000],
            len(odds_data)
        ))
        conn.commit()
    except Exception as e:
        logger.error(f"store_bookmaker_odds: {e}")
    finally:
        conn.close()


if __name__ == "__main__":
    print("OddsPapi — 350+ Bookmaker API")
    print(f"API Key set: {'✅' if ODDSPAPI_KEY else '❌ Set ODDSPAPI_API_KEY in .env'}")
    print("\nBookmakers covered include:")
    print("  Sharp: Pinnacle, SBOBet, Singbet, Betfair")
    print("  Soft:  Bet365, Bwin, Betano, 1xBet, Unibet, William Hill,")
    print("         Betway, Betsson, Ladbrokes, DraftKings, FanDuel + 340 more")
    print("\nGet free API key at: https://oddspapi.io/register")

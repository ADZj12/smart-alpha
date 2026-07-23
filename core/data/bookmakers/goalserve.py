"""
smart-alpha/core/data/bookmakers/goalserve.py
Goalserve — 50+ bookmakers, 1-second live in-play odds
Covers: Bet365, Bwin, Betano, 1xBet, Unibet, Pinnacle,
        Betfair, Betfred, Ladbrokes, William Hill, SBOBet,
        Marathon, 188Bet, Betsson, Tipico, Betway, Sportingbet
Features: Pre-match every 30s, Live every 1s, 250+ markets,
          Asian Handicap, Player Props, Ball position coordinates
Docs: https://www.goalserve.com/en/sport-data-feeds/odds-api
Contact: support@goalserve.com for test account
"""

import requests
import logging
import time
import os
import xml.etree.ElementTree as ET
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
    filename=LOGS_DIR / "goalserve.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

GOALSERVE_BASE = "https://www.goalserve.com/getfeed"
GOALSERVE_KEY = os.getenv("GOALSERVE_API_KEY", "")

# Bookmakers available in Goalserve
GOALSERVE_BOOKS = [
    "bet365", "bwin", "betano", "1xbet", "unibet", "pinnacle",
    "betfair", "betfred", "ladbrokes", "williamhill", "sbobet",
    "marathonbet", "188bet", "betsson", "tipico", "betway",
    "sportingbet", "dafabet", "10bet", "expect"
]

# Sports codes for Goalserve
SPORT_CODES = {
    "soccer":           "soccer",
    "tennis":           "tennis",
    "basketball":       "basketball",
    "baseball":         "baseball",
    "cricket":          "cricket",
    "american_football": "american-football",
    "ice_hockey":       "ice-hockey",
    "rugby_union":      "rugby",
    "aussie_rules":     "aussie-rules",
    "handball":         "handball",
    "volleyball":       "volleyball",
    "futsal":           "futsal",
    "mma":              "mma",
    "boxing":           "boxing",
    "esports":          "esports",
}


def _get(endpoint: str, params: dict = None,
         fmt: str = "json") -> dict | None:
    """Safe GET to Goalserve. Supports JSON and XML responses."""
    if not GOALSERVE_KEY:
        logger.warning("GOALSERVE_API_KEY not set. Contact support@goalserve.com")
        return None
    try:
        base_params = {"APIkey": GOALSERVE_KEY, "format": fmt}
        if params:
            base_params.update(params)
        r = requests.get(
            f"{GOALSERVE_BASE}/{endpoint}",
            params=base_params,
            timeout=10
        )
        r.raise_for_status()
        if fmt == "json":
            return r.json()
        else:
            return r.text  # Return XML as string
    except requests.RequestException as e:
        logger.error(f"Goalserve GET {endpoint}: {e}")
        return None


# ══════════════════════════════════════════════════════════
# PRE-MATCH ODDS (Updated every 30 seconds)
# ══════════════════════════════════════════════════════════
def get_prematch_odds(sport: str = "soccer",
                      league_id: str = None,
                      bookmakers: list = None) -> dict | None:
    """
    Get pre-match odds from 50+ bookmakers.
    Updated every 30 seconds for accuracy.
    """
    params = {"sport": sport}
    if league_id:
        params["leagueId"] = league_id
    if bookmakers:
        params["bookmakers"] = ",".join(bookmakers)
    return _get("odds/prematch", params)


def get_prematch_odds_all_books(sport: str = "soccer") -> list:
    """
    Get pre-match odds from ALL 50 bookmakers at once.
    This is the primary feed for our arbitrage scanner.
    """
    data = get_prematch_odds(sport)
    if not data:
        return []
    try:
        return data.get("odds", {}).get("matches", [])
    except (KeyError, AttributeError):
        return []


# ══════════════════════════════════════════════════════════
# LIVE IN-PLAY ODDS (Updated every 1 second — critical for live arb)
# ══════════════════════════════════════════════════════════
def get_live_odds(sport: str = "soccer") -> list:
    """
    Get LIVE in-play odds updated every 1 second.
    This is the fastest feed available for live arbitrage.
    Includes: ball position, match time, score, momentum.
    """
    data = _get("odds/live", {"sport": sport})
    if not data:
        return []
    try:
        return data.get("live_odds", {}).get("matches", [])
    except (KeyError, AttributeError):
        return []


def stream_live_odds(sport: str = "soccer",
                     callback=None, interval: float = 1.0,
                     max_polls: int = 3600):
    """
    Stream live odds by polling every `interval` seconds.
    callback: function called with each update
    max_polls: stop after N polls (default 1 hour)
    This simulates WebSocket streaming via rapid polling.
    """
    print(f"📡 Streaming live {sport} odds (every {interval}s)...")
    polls = 0
    while polls < max_polls:
        try:
            odds = get_live_odds(sport)
            if odds and callback:
                callback(odds)
            elif odds:
                logger.info(f"Live update: {len(odds)} matches")
            time.sleep(interval)
            polls += 1
        except KeyboardInterrupt:
            print("Streaming stopped.")
            break
        except Exception as e:
            logger.error(f"Stream error: {e}")
            time.sleep(5)


# ══════════════════════════════════════════════════════════
# MARKET TYPES (250+ markets)
# ══════════════════════════════════════════════════════════
def get_asian_handicap(sport: str = "soccer",
                        fixture_id: str = None) -> dict | None:
    """
    Asian Handicap odds — crucial for soccer arbitrage.
    More liquid than moneyline in European/Asian markets.
    """
    params = {"sport": sport, "market": "asian-handicap"}
    if fixture_id:
        params["matchId"] = fixture_id
    return _get("odds/asian-handicap", params)


def get_player_props(sport: str = "soccer",
                      fixture_id: str = None) -> dict | None:
    """Player prop markets — first goal, anytime scorer, assists, etc."""
    params = {"sport": sport, "market": "player-props"}
    if fixture_id:
        params["matchId"] = fixture_id
    return _get("odds/player-props", params)


def get_over_under(sport: str = "soccer",
                    fixture_id: str = None,
                    line: float = 2.5) -> dict | None:
    """Over/Under totals markets."""
    params = {"sport": sport, "market": f"over-under-{line}"}
    if fixture_id:
        params["matchId"] = fixture_id
    return _get("odds/over-under", params)


def get_correct_score(fixture_id: str) -> dict | None:
    """Correct score market — high odds, good for arb."""
    return _get("odds/correct-score", {"matchId": fixture_id})


# ══════════════════════════════════════════════════════════
# LIVE SCORES + BALL POSITION
# ══════════════════════════════════════════════════════════
def get_live_scores(sport: str = "soccer") -> list:
    """
    Get live match scores with real-time updates.
    Includes: score, match time, ball position coordinates.
    """
    data = _get("scores/live", {"sport": sport})
    if not data:
        return []
    try:
        return data.get("scores", {}).get("matches", [])
    except (KeyError, AttributeError):
        return []


def get_ball_position(fixture_id: str) -> dict | None:
    """
    Get real-time ball position coordinates during a match.
    Useful for in-play trading — predict next goal based on pressure.
    """
    return _get("ball-position", {"matchId": fixture_id})


# ══════════════════════════════════════════════════════════
# ARBITRAGE DETECTION (Goalserve-specific)
# ══════════════════════════════════════════════════════════
def find_live_arbitrage(sport: str = "soccer",
                         min_profit: float = 0.3) -> list:
    """
    Find live in-play arbitrage across all Goalserve bookmakers.
    Live arb moves fast — this needs to run every 1-2 seconds.
    """
    matches = get_live_odds(sport)
    if not matches:
        return []

    opportunities = []
    for match in matches:
        try:
            bookmakers = match.get("bookmakers", [])
            if len(bookmakers) < 2:
                continue

            # Find best back price for each outcome across all books
            best_home = {"price": 0, "book": ""}
            best_away = {"price": 0, "book": ""}
            best_draw = {"price": 0, "book": ""}

            for bk in bookmakers:
                bk_name = bk.get("name", "")
                markets = bk.get("markets", {})
                h2h = markets.get("moneyline", {})

                home_price = float(h2h.get("home", 0) or 0)
                away_price = float(h2h.get("away", 0) or 0)
                draw_price = float(h2h.get("draw", 0) or 0)

                if home_price > best_home["price"]:
                    best_home = {"price": home_price, "book": bk_name}
                if away_price > best_away["price"]:
                    best_away = {"price": away_price, "book": bk_name}
                if draw_price > best_draw["price"]:
                    best_draw = {"price": draw_price, "book": bk_name}

            if not best_home["price"] or not best_away["price"]:
                continue

            # Arb margin
            arb = 1 / best_home["price"] + 1 / best_away["price"]
            if best_draw["price"]:
                arb += 1 / best_draw["price"]

            if arb < 1.0:
                profit_pct = round((1 - arb) * 100, 2)
                if profit_pct >= min_profit:
                    opportunities.append({
                        "type": "live_sports_arb",
                        "sport": sport,
                        "match": match.get("name", ""),
                        "fixture_id": match.get("id", ""),
                        "match_time": match.get("time", ""),
                        "score": match.get("score", ""),
                        "arb_margin": round(arb, 4),
                        "profit_pct": profit_pct,
                        "best_home": best_home,
                        "best_away": best_away,
                        "best_draw": best_draw if best_draw["price"] else None,
                        "detected_at": datetime.utcnow().isoformat(),
                        "urgency": "CRITICAL"  # Live arb must act NOW
                    })
        except Exception as e:
            logger.error(f"Live arb detection error: {e}")
            continue

    return sorted(opportunities, key=lambda x: x["profit_pct"], reverse=True)


def compare_books_for_fixture(fixture_id: str,
                               sport: str = "soccer") -> dict:
    """
    Full comparison of all bookmaker odds for one fixture.
    Returns best price per outcome and identifies arb opportunities.
    """
    data = get_prematch_odds(sport, bookmakers=None)
    if not data:
        return {}

    comparison = {
        "fixture_id": fixture_id,
        "bookmaker_prices": {},
        "best_prices": {},
        "arb_detected": False,
        "profit_pct": 0
    }

    try:
        matches = data.get("odds", {}).get("matches", [])
        for match in matches:
            if str(match.get("id")) != str(fixture_id):
                continue

            for bk in match.get("bookmakers", []):
                bk_name = bk.get("name", "")
                h2h = bk.get("markets", {}).get("moneyline", {})
                comparison["bookmaker_prices"][bk_name] = {
                    "home": float(h2h.get("home", 0) or 0),
                    "draw": float(h2h.get("draw", 0) or 0),
                    "away": float(h2h.get("away", 0) or 0),
                }

        # Find best prices
        all_home = [(p["home"], bk) for bk, p in
                    comparison["bookmaker_prices"].items() if p["home"]]
        all_away = [(p["away"], bk) for bk, p in
                    comparison["bookmaker_prices"].items() if p["away"]]
        all_draw = [(p["draw"], bk) for bk, p in
                    comparison["bookmaker_prices"].items() if p["draw"]]

        if all_home:
            comparison["best_prices"]["home"] = max(all_home, key=lambda x: x[0])
        if all_away:
            comparison["best_prices"]["away"] = max(all_away, key=lambda x: x[0])
        if all_draw:
            comparison["best_prices"]["draw"] = max(all_draw, key=lambda x: x[0])

        # Check arb
        best = comparison["best_prices"]
        if "home" in best and "away" in best:
            arb = 1 / best["home"][0] + 1 / best["away"][0]
            if "draw" in best:
                arb += 1 / best["draw"][0]
            if arb < 1.0:
                comparison["arb_detected"] = True
                comparison["profit_pct"] = round((1 - arb) * 100, 2)

    except Exception as e:
        logger.error(f"compare_books_for_fixture: {e}")

    return comparison


# ══════════════════════════════════════════════════════════
# STORE + SYNC
# ══════════════════════════════════════════════════════════
def store_goalserve_odds(sport: str, matches: list):
    """Store Goalserve odds data to database."""
    if not matches:
        return 0
    conn = get_connection()
    stored = 0
    for match in matches:
        try:
            conn.execute("""
                INSERT INTO bookmaker_odds
                    (fixture_id, sport, odds_json, bookmaker_count, fetched_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(fixture_id) DO UPDATE SET
                    odds_json=excluded.odds_json,
                    fetched_at=CURRENT_TIMESTAMP
            """, (
                str(match.get("id", "")),
                sport,
                str(match)[:5000],
                len(match.get("bookmakers", []))
            ))
            stored += 1
        except Exception as e:
            logger.error(f"store goalserve: {e}")
    conn.commit()
    conn.close()
    return stored


def sync_goalserve(sports: list = None) -> dict:
    """Sync all Goalserve data."""
    if sports is None:
        sports = ["soccer", "basketball", "tennis"]
    print("⚽ Syncing Goalserve bookmaker data...")
    results = {}
    for sport in sports:
        matches = get_prematch_odds_all_books(sport)
        stored = store_goalserve_odds(sport, matches)
        results[sport] = stored
        print(f"  ✅ {sport}: {stored} matches stored")
    return results


if __name__ == "__main__":
    print("Goalserve — 50+ Bookmaker Live Odds API")
    print(f"API Key: {'✅ Set' if GOALSERVE_KEY else '❌ Get from goalserve.com'}")
    print("\nBookmakers covered:")
    for bk in GOALSERVE_BOOKS:
        print(f"  • {bk}")
    print("\nContact: support@goalserve.com for test account")

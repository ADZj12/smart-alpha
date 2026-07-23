"""
smart-alpha/core/data/sports/sports_apis.py
Sports data — The Odds API, API-Football, SportsTensor
Used for: sports arbitrage, prediction market signals, event data
"""

import requests
import logging
import os
from pathlib import Path
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR, ODDS_API_KEY
from core.database.db import get_connection

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "sports.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TIMEOUT = 10
HEADERS = {"User-Agent": "SmartAlpha/1.0"}


def _get(url: str, params: dict = None) -> dict | list | None:
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"GET {url}: {e}")
        return None


# ══════════════════════════════════════════════════════════
# THE ODDS API — 40+ bookmakers, sports arbitrage detection
# Free tier: 500 requests/month
# Get key: https://the-odds-api.com
# ══════════════════════════════════════════════════════════
ODDS_API_BASE = "https://api.the-odds-api.com/v4"

SPORTS_KEYS = [
    "soccer_epl",
    "soccer_spain_la_liga",
    "soccer_germany_bundesliga",
    "basketball_nba",
    "americanfootball_nfl",
    "baseball_mlb",
    "icehockey_nhl",
    "tennis_atp_french_open",
    "mma_mixed_martial_arts",
    "cricket_test_match"
]


def odds_get_sports() -> list:
    """Get all available sports from The Odds API."""
    data = _get(f"{ODDS_API_BASE}/sports",
                {"apiKey": ODDS_API_KEY, "all": "true"})
    return data if isinstance(data, list) else []


def odds_get_events(sport: str, regions: str = "eu,uk,us",
                    markets: str = "h2h") -> list:
    """
    Get odds for a sport across bookmakers.
    regions: us, uk, eu, au
    markets: h2h (moneyline), spreads, totals
    """
    if not ODDS_API_KEY:
        logger.warning("ODDS_API_KEY not set.")
        return []
    data = _get(f"{ODDS_API_BASE}/sports/{sport}/odds", {
        "apiKey": ODDS_API_KEY,
        "regions": regions,
        "markets": markets,
        "oddsFormat": "decimal",
        "dateFormat": "iso"
    })
    return data if isinstance(data, list) else []


def odds_find_arbitrage(sport: str) -> list:
    """
    Fetch odds and find sure-bet arbitrage opportunities.
    Returns events where backing all outcomes guarantees profit.
    """
    events = odds_get_events(sport, regions="eu,uk,us,au")
    if not events:
        return []

    opportunities = []
    for event in events:
        bookmakers = event.get("bookmakers", [])
        if len(bookmakers) < 2:
            continue

        # Find best odds for each outcome across ALL bookmakers
        best_odds = {}  # {outcome: (best_odd, bookmaker)}

        for bk in bookmakers:
            bk_name = bk.get("key", "")
            for market in bk.get("markets", []):
                if market.get("key") != "h2h":
                    continue
                for outcome in market.get("outcomes", []):
                    name = outcome.get("name")
                    price = float(outcome.get("price", 0))
                    if name not in best_odds or price > best_odds[name][0]:
                        best_odds[name] = (price, bk_name)

        if len(best_odds) < 2:
            continue

        # Calculate arbitrage margin
        try:
            arb_sum = sum(1 / odds for odds, _ in best_odds.values()
                          if odds > 0)
            if arb_sum < 1.0:
                profit_pct = round((1 - arb_sum) * 100, 2)
                opportunities.append({
                    "sport": sport,
                    "event": f"{event.get('home_team')} vs {event.get('away_team')}",
                    "commence_time": event.get("commence_time"),
                    "arb_margin": round(arb_sum, 4),
                    "profit_pct": profit_pct,
                    "best_odds": {
                        name: {"odds": odds, "bookmaker": bk}
                        for name, (odds, bk) in best_odds.items()
                    },
                    "stake_allocation": {
                        name: round((1 / odds) / arb_sum * 100, 2)
                        for name, (odds, _) in best_odds.items()
                    }
                })
        except ZeroDivisionError:
            continue

    return sorted(opportunities, key=lambda x: x["profit_pct"], reverse=True)


def scan_all_sports_arbitrage() -> list:
    """Scan all sports for arbitrage opportunities."""
    print("⚽ Scanning sports arbitrage...")
    all_opportunities = []
    for sport in SPORTS_KEYS[:5]:  # Limit to 5 to save API quota
        opps = odds_find_arbitrage(sport)
        if opps:
            all_opportunities.extend(opps)
            print(f"  {sport}: {len(opps)} arb opportunities")
    print(f"  Total: {len(all_opportunities)} sports arb opportunities")
    return all_opportunities


# ══════════════════════════════════════════════════════════
# API-FOOTBALL — Live scores, stats, fixtures, predictions
# Free tier: 100 requests/day
# Get key: https://www.api-football.com/
# ══════════════════════════════════════════════════════════
APIFOOTBALL_BASE = "https://v3.football.api-sports.io"

def football_get_fixtures(league_id: int = 39,
                          season: int = 2025) -> list:
    """Get upcoming fixtures. league_id=39 is EPL."""
    key = os.getenv("API_FOOTBALL_KEY", "")
    if not key:
        return []
    data = _get(f"{APIFOOTBALL_BASE}/fixtures", {
        "league": league_id, "season": season, "status": "NS"
    }, headers={"x-apisports-key": key})
    try:
        return data["response"]
    except (KeyError, TypeError):
        return []


def football_get_predictions(fixture_id: int) -> dict | None:
    """Get AI predictions for a fixture."""
    key = os.getenv("API_FOOTBALL_KEY", "")
    if not key:
        return None
    data = _get(f"{APIFOOTBALL_BASE}/predictions",
                {"fixture": fixture_id},
                headers={"x-apisports-key": key})
    try:
        return data["response"][0]
    except (KeyError, IndexError, TypeError):
        return None


def football_get_standings(league_id: int = 39,
                            season: int = 2025) -> list:
    """Get league standings."""
    key = os.getenv("API_FOOTBALL_KEY", "")
    if not key:
        return []
    data = _get(f"{APIFOOTBALL_BASE}/standings",
                {"league": league_id, "season": season},
                headers={"x-apisports-key": key})
    try:
        return data["response"][0]["league"]["standings"]
    except (KeyError, IndexError, TypeError):
        return []


# ══════════════════════════════════════════════════════════
# SPORTSTENSOR — Decentralized AI sports predictions
# Free, no key needed
# ══════════════════════════════════════════════════════════
SPORTSTENSOR_BASE = "https://api.sportstensor.com/v1"

def sportstensor_get_predictions(sport: str = "football") -> list:
    """Get AI-powered sports predictions from SportsTensor."""
    data = _get(f"{SPORTSTENSOR_BASE}/predictions", {"sport": sport})
    if not data:
        return []
    return data if isinstance(data, list) else data.get("predictions", [])


def sportstensor_get_top_picks() -> list:
    """Get highest confidence picks."""
    data = _get(f"{SPORTSTENSOR_BASE}/top-picks")
    if not data:
        return []
    return data if isinstance(data, list) else data.get("picks", [])


# ══════════════════════════════════════════════════════════
# STORE SPORTS DATA
# ══════════════════════════════════════════════════════════
def store_sports_odds(sport: str, events: list):
    """Store sports odds to database."""
    if not events:
        return 0
    conn = get_connection()
    stored = 0
    for event in events:
        try:
            conn.execute("""
                INSERT INTO sports_events
                    (sport, event_name, home_team, away_team,
                     commence_time, bookmakers_count, raw_data)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                sport,
                f"{event.get('home_team')} vs {event.get('away_team')}",
                event.get("home_team", ""),
                event.get("away_team", ""),
                event.get("commence_time", ""),
                len(event.get("bookmakers", [])),
                str(event)[:1000]
            ))
            stored += 1
        except Exception as e:
            logger.error(f"Store sports event error: {e}")
    conn.commit()
    conn.close()
    return stored


def sync_all_sports():
    """Full sync of all sports data."""
    print("🏃 Syncing sports data...")
    results = {}

    # The Odds API
    for sport in SPORTS_KEYS[:3]:
        events = odds_get_events(sport)
        stored = store_sports_odds(sport, events)
        results[sport] = stored

    # SportsTensor predictions
    predictions = sportstensor_get_predictions()
    results["sportstensor"] = len(predictions)

    print(f"  Sports sync complete: {sum(results.values())} records")
    return results


if __name__ == "__main__":
    print("Testing sports APIs...")
    sports = odds_get_sports()
    print(f"Available sports: {len(sports)}")
    if sports:
        print(f"  Sample: {sports[0].get('title', '')} ({sports[0].get('key', '')})")

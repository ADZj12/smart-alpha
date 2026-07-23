"""
smart-alpha/core/data/bookmakers/draftkings.py
DraftKings Sportsbook Integration — READ ONLY (legal)
NBA, NFL, NHL, MLB odds + player props + spreads + totals

⚠️  LEGAL NOTE: DraftKings has NO official trading API.
Auto-bet placement violates ToS = account closure + voided winnings.

This module is READ-ONLY for analysis & signals:
✅ Pull odds for arbitrage detection
✅ Compare vs sharp books for value bets
✅ Generate manual bet recommendations
❌ Never auto-place bets on DraftKings

Strategy: DK signals → manual placement OR auto-execute on Betfair/Smarkets
"""

import requests
import logging
import time
from pathlib import Path
from datetime import datetime, timezone

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "draftkings.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

DK_API_BASE = "https://api.draftkings.com"
DK_SPORTSBOOK_BASE = "https://sportsbook-us-il.draftkings.com/sites/US-IL-SB/api/v5"

EVENT_GROUPS = {
    "nba": 42648, "nfl": 88808, "nhl": 42133, "mlb": 84240,
    "ncaab": 92483, "ncaaf": 87637, "wnba": 59425,
    "mma": 9034, "boxing": 5328, "soccer_epl": 40253,
    "tennis_atp": 87830, "tennis_wta": 87831,
    "golf": 9000, "esports": 45580
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept": "application/json",
}


def _get(url, params=None):
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=10)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error(f"DK GET {url}: {e}")
        return None


def get_event_group(sport="nba"):
    """Get full event group for a sport."""
    eg_id = EVENT_GROUPS.get(sport.lower())
    if not eg_id:
        return None
    return _get(f"{DK_SPORTSBOOK_BASE}/eventgroups/{eg_id}",
                {"format": "json"})


def get_nba_odds():
    """Get all NBA games with DraftKings odds."""
    data = get_event_group("nba")
    if not data:
        return []

    games = []
    try:
        event_group = data.get("eventGroup", {})
        events = event_group.get("events", [])
        offer_categories = event_group.get("offerCategories", [])

        offers_by_event = {}
        for category in offer_categories:
            for sub in category.get("offerSubcategoryDescriptors", []):
                sub_data = sub.get("offerSubcategory", {})
                for offer_group in sub_data.get("offers", []):
                    for offer in offer_group:
                        eid = offer.get("eventId")
                        if eid:
                            offers_by_event.setdefault(eid, []).append(offer)

        for event in events:
            eid = event.get("eventId")
            game = {
                "event_id": eid,
                "name": event.get("name", ""),
                "start_date": event.get("startDate", ""),
                "team_home": event.get("teamName1", ""),
                "team_away": event.get("teamName2", ""),
                "league": "NBA",
                "moneyline": {}, "spread": {}, "total": {}
            }
            for offer in offers_by_event.get(eid, []):
                label = offer.get("label", "").lower()
                outcomes = offer.get("outcomes", [])
                if "moneyline" in label or label == "money line":
                    for o in outcomes:
                        team = o.get("label", "")
                        game["moneyline"][team] = {
                            "american": o.get("oddsAmerican"),
                            "decimal": float(o.get("oddsDecimal", 0) or 0)
                        }
                elif "spread" in label:
                    for o in outcomes:
                        game["spread"][o.get("label", "")] = {
                            "line": o.get("line"),
                            "american": o.get("oddsAmerican"),
                            "decimal": o.get("oddsDecimal")
                        }
                elif "total" in label:
                    for o in outcomes:
                        game["total"][o.get("label", "")] = {
                            "line": o.get("line"),
                            "american": o.get("oddsAmerican"),
                            "decimal": o.get("oddsDecimal")
                        }
            games.append(game)
    except Exception as e:
        logger.error(f"Parse NBA: {e}")
    return games


def get_nba_player_props(event_id=None):
    """Get NBA player props (points, rebounds, assists)."""
    url = (f"{DK_SPORTSBOOK_BASE}/eventgroups/{EVENT_GROUPS['nba']}"
           "/categories/583")
    data = _get(url, {"format": "json"})
    if not data:
        return []

    props = []
    try:
        for category in data.get("eventGroup", {}).get("offerCategories", []):
            for sub in category.get("offerSubcategoryDescriptors", []):
                sub_label = sub.get("name", "")
                sub_data = sub.get("offerSubcategory", {})
                for offer_group in sub_data.get("offers", []):
                    for offer in offer_group:
                        for o in offer.get("outcomes", []):
                            props.append({
                                "event_id": offer.get("eventId"),
                                "prop_type": sub_label,
                                "player": o.get("participant"),
                                "label": o.get("label"),
                                "line": o.get("line"),
                                "american_odds": o.get("oddsAmerican"),
                                "decimal_odds": o.get("oddsDecimal")
                            })
    except Exception as e:
        logger.error(f"Parse props: {e}")
    return props


def get_sport_odds(sport):
    """Get odds for any supported sport."""
    if sport.lower() == "nba":
        return get_nba_odds()
    data = get_event_group(sport)
    if not data:
        return []
    games = []
    try:
        for event in data.get("eventGroup", {}).get("events", []):
            games.append({
                "event_id": event.get("eventId"),
                "name": event.get("name"),
                "start_date": event.get("startDate"),
                "team_home": event.get("teamName1", ""),
                "team_away": event.get("teamName2", ""),
                "league": sport.upper()
            })
    except Exception as e:
        logger.error(f"Parse {sport}: {e}")
    return games


# Odds conversion utilities
def american_to_decimal(american):
    if american > 0:
        return round((american / 100) + 1, 4)
    return round((100 / abs(american)) + 1, 4)


def decimal_to_american(decimal):
    if decimal >= 2.0:
        return int((decimal - 1) * 100)
    return int(-100 / (decimal - 1))


def implied_probability(decimal_odds):
    return round(1 / decimal_odds * 100, 2) if decimal_odds > 0 else 0


def find_dk_value_bets(sharp_odds, dk_games, min_edge_pct=2.0):
    """Find value bets — DK price > sharp book price."""
    value_bets = []
    for game in dk_games:
        sharp_match = None
        for sharp_event, sharp_data in sharp_odds.items():
            if any(t.lower() in sharp_event.lower()
                   for t in [game.get("team_home", ""),
                             game.get("team_away", "")] if t):
                sharp_match = sharp_data
                break
        if not sharp_match:
            continue
        for team, dk_odds in game.get("moneyline", {}).items():
            dk_d = dk_odds.get("decimal")
            sharp_d = sharp_match.get(team)
            if not dk_d or not sharp_d:
                continue
            edge = ((dk_d - sharp_d) / sharp_d) * 100
            if edge >= min_edge_pct:
                value_bets.append({
                    "type": "dk_value_bet",
                    "game": game.get("name"),
                    "team": team,
                    "dk_decimal": dk_d,
                    "dk_american": dk_odds.get("american"),
                    "sharp_decimal": sharp_d,
                    "edge_pct": round(edge, 2),
                    "recommendation": f"BACK {team} on DraftKings @ {dk_odds.get('american')}",
                    "execution": "MANUAL — place on DraftKings yourself",
                    "detected_at": datetime.utcnow().isoformat()
                })
    return sorted(value_bets, key=lambda x: x["edge_pct"], reverse=True)


def find_dk_arb_with_betfair(dk_games, betfair_markets):
    """
    Arb between DraftKings (back manually) and Betfair (lay automated).
    """
    opportunities = []
    for dk_game in dk_games:
        for team, dk_odds in dk_game.get("moneyline", {}).items():
            dk_d = dk_odds.get("decimal")
            if not dk_d:
                continue
            for bf_market in betfair_markets:
                for runner in bf_market.get("runners", []):
                    if team.lower() in str(runner.get("name", "")).lower():
                        bf_lay = runner.get("best_lay_price")
                        if not bf_lay:
                            continue
                        if dk_d > bf_lay:
                            net_dk = dk_d
                            net_bf = bf_lay * 1.05  # 5% Betfair commission
                            profit = ((net_dk - net_bf) / net_bf) * 100
                            if profit > 0.5:
                                opportunities.append({
                                    "type": "dk_betfair_arb",
                                    "game": dk_game.get("name"),
                                    "team": team,
                                    "back_on": "DraftKings (MANUAL)",
                                    "back_price": dk_d,
                                    "back_american": dk_odds.get("american"),
                                    "lay_on": "Betfair (AUTO)",
                                    "lay_price": bf_lay,
                                    "profit_pct": round(profit, 2),
                                    "instructions": [
                                        f"1. Place bet on {team} at DraftKings",
                                        f"2. Auto-lay {team} on Betfair @ {bf_lay}",
                                        f"3. Guaranteed profit ~{profit:.2f}%"
                                    ],
                                    "detected_at": datetime.utcnow().isoformat()
                                })
    return sorted(opportunities, key=lambda x: x["profit_pct"], reverse=True)


def store_dk_odds(games, sport="nba"):
    if not games:
        return 0
    conn = get_connection()
    stored = 0
    for game in games:
        try:
            conn.execute("""
                INSERT INTO bookmaker_odds
                    (fixture_id, sport, odds_json, bookmaker_count, fetched_at)
                VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(fixture_id) DO UPDATE SET
                    odds_json=excluded.odds_json,
                    fetched_at=CURRENT_TIMESTAMP
            """, (
                f"dk_{game.get('event_id', '')}",
                sport,
                str(game)[:5000]
            ))
            stored += 1
        except Exception as e:
            logger.error(f"store DK: {e}")
    conn.commit()
    conn.close()
    return stored


def sync_draftkings(sports=None):
    """Sync DraftKings odds for multiple sports."""
    if sports is None:
        sports = ["nba", "nfl", "nhl", "mlb"]
    print("🏀 Syncing DraftKings odds...")
    results = {}
    for sport in sports:
        try:
            games = get_sport_odds(sport)
            stored = store_dk_odds(games, sport)
            results[sport] = stored
            print(f"  ✅ {sport.upper()}: {stored} games")
            time.sleep(1)
        except Exception as e:
            logger.error(f"Sync {sport}: {e}")
            results[sport] = 0
    log_audit("dk_sync", "draftkings",
              f"Synced {sum(results.values())} games")
    return results


def get_today_nba_summary():
    """Quick NBA summary for dashboard."""
    games = get_nba_odds()
    today = datetime.now(timezone.utc).date()
    today_games = []
    for game in games:
        try:
            gd = datetime.fromisoformat(
                game.get("start_date", "").replace("Z", "+00:00")
            ).date()
            if gd == today:
                today_games.append(game)
        except (ValueError, AttributeError):
            continue
    return {
        "date": today.isoformat(),
        "game_count": len(today_games),
        "games": today_games,
        "fetched_at": datetime.utcnow().isoformat()
    }


if __name__ == "__main__":
    print("=" * 60)
    print("  DraftKings NBA Sportsbook (READ-ONLY)")
    print("=" * 60)
    summary = get_today_nba_summary()
    print(f"\nFound {summary['game_count']} games today")
    for game in summary["games"][:3]:
        print(f"\n  📍 {game['name']}")
        if game.get("moneyline"):
            for team, odds in game["moneyline"].items():
                print(f"     {team}: {odds.get('american')} "
                      f"({odds.get('decimal')})")

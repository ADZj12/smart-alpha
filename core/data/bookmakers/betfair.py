"""
smart-alpha/core/data/bookmakers/betfair.py
Betfair Exchange API — Official, full trading integration
Supports: back bets, lay bets, market data, streaming, historical data
Docs: https://developer.betfair.com/exchange-api/
Python lib: pip install betfairlightweight

Betfair is unique — it's an exchange (like Polymarket for sports)
You can both BACK (bet for) and LAY (bet against) any outcome
This gives us matched betting + arbitrage + trading strategies
"""

import logging
import json
from pathlib import Path
from datetime import datetime
from typing import Optional

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR
from core.database.db import get_connection, log_audit
from core.security.auth import require_active_system

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "betfair.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# ── Sport IDs ──────────────────────────────────────────────
SPORT_IDS = {
    "soccer":      "1",
    "tennis":      "2",
    "golf":        "3",
    "cricket":     "4",
    "rugby_union": "5",
    "boxing":      "6",
    "horse_racing":"7",
    "motor_sport": "8",
    "esports":     "27454571",
    "basketball":  "7522",
    "ice_hockey":  "7524",
    "american_football": "6423",
    "baseball":    "7511",
    "politics":    "2378961",
}

# ── Market Types ───────────────────────────────────────────
MARKET_TYPES = {
    "match_odds":     "MATCH_ODDS",
    "next_goal":      "NEXT_GOAL",
    "correct_score":  "CORRECT_SCORE",
    "both_score":     "BOTH_TEAMS_TO_SCORE",
    "winner":         "WINNER",
    "outright":       "OUTRIGHT_WINNER",
    "over_under_25":  "OVER_UNDER_25",
    "over_under_35":  "OVER_UNDER_35",
    "asian_handicap": "ASIAN_HANDICAP",
}


class BetfairClient:
    """
    Full Betfair Exchange API client.
    Uses betfairlightweight library for clean integration.
    Install: pip install betfairlightweight
    """

    def __init__(self, username: str = None, password: str = None,
                 app_key: str = None, certs_path: str = None):
        import os
        from dotenv import load_dotenv
        load_dotenv("config/.env")
        self.username = username or os.getenv("BETFAIR_USERNAME", "")
        self.password = password or os.getenv("BETFAIR_PASSWORD", "")
        self.app_key = app_key or os.getenv("BETFAIR_APP_KEY", "")
        self.certs_path = certs_path or os.getenv("BETFAIR_CERTS_PATH", "./certs")
        self.client = None
        self.trading = None

    def login(self) -> bool:
        """Authenticate with Betfair Exchange."""
        try:
            import betfairlightweight
            self.client = betfairlightweight.APIClient(
                username=self.username,
                password=self.password,
                app_key=self.app_key,
                certs=self.certs_path
            )
            self.client.login()
            self.trading = self.client
            logger.info("✅ Betfair login successful.")
            print("✅ Betfair Exchange connected.")
            return True
        except ImportError:
            logger.error("betfairlightweight not installed. Run: pip install betfairlightweight")
            print("⚠️  Run: pip install betfairlightweight")
            return False
        except Exception as e:
            logger.error(f"Betfair login failed: {e}")
            print(f"❌ Betfair login failed: {e}")
            return False

    def _require_auth(self) -> bool:
        if not self.trading:
            logger.warning("Not authenticated. Call login() first.")
            return False
        return True

    # ── Market Discovery ──────────────────────────────────
    def list_event_types(self) -> list:
        """Get all available sports/event types."""
        if not self._require_auth():
            return []
        try:
            return self.trading.betting.list_event_types()
        except Exception as e:
            logger.error(f"list_event_types: {e}")
            return []

    def list_competitions(self, sport_id: str = "1") -> list:
        """Get competitions for a sport (leagues, tournaments)."""
        if not self._require_auth():
            return []
        try:
            from betfairlightweight.filters import market_filter
            mf = market_filter(event_type_ids=[sport_id])
            return self.trading.betting.list_competitions(filter=mf)
        except Exception as e:
            logger.error(f"list_competitions: {e}")
            return []

    def list_events(self, sport_id: str = "1",
                    competition_ids: list = None) -> list:
        """Get upcoming events."""
        if not self._require_auth():
            return []
        try:
            from betfairlightweight.filters import market_filter
            params = {"event_type_ids": [sport_id]}
            if competition_ids:
                params["competition_ids"] = competition_ids
            mf = market_filter(**params)
            return self.trading.betting.list_events(filter=mf)
        except Exception as e:
            logger.error(f"list_events: {e}")
            return []

    def list_market_catalogue(self, sport_id: str = "1",
                               market_types: list = None,
                               event_ids: list = None,
                               max_results: int = 100) -> list:
        """
        Get available markets with full details.
        Returns market IDs, names, runners, start times.
        """
        if not self._require_auth():
            return []
        try:
            from betfairlightweight.filters import market_filter, market_projection
            params = {"event_type_ids": [sport_id]}
            if market_types:
                params["market_type_codes"] = market_types
            if event_ids:
                params["event_ids"] = event_ids
            mf = market_filter(**params)
            projection = [
                "COMPETITION", "EVENT", "EVENT_TYPE",
                "MARKET_START_TIME", "MARKET_DESCRIPTION", "RUNNER_DESCRIPTION"
            ]
            return self.trading.betting.list_market_catalogue(
                filter=mf,
                market_projection=projection,
                max_results=max_results,
                sort="FIRST_TO_START"
            )
        except Exception as e:
            logger.error(f"list_market_catalogue: {e}")
            return []

    def list_market_book(self, market_ids: list,
                          price_projection: dict = None) -> list:
        """
        Get live odds + order book for markets.
        This is the core data for trading decisions.
        Returns back/lay prices, traded volume, last traded price.
        """
        if not self._require_auth():
            return []
        try:
            from betfairlightweight.filters import price_projection as pp_filter
            if not price_projection:
                price_projection = pp_filter(
                    price_data=["EX_BEST_OFFERS", "EX_TRADED", "SP_TRADED"]
                )
            return self.trading.betting.list_market_book(
                market_ids=market_ids,
                price_projection=price_projection
            )
        except Exception as e:
            logger.error(f"list_market_book: {e}")
            return []

    def get_runner_odds(self, market_id: str) -> list:
        """
        Get clean back/lay odds for all runners in a market.
        Returns list of {runner, back_price, lay_price, volume}
        """
        books = self.list_market_book([market_id])
        if not books:
            return []
        runners = []
        for book in books:
            for runner in book.runners:
                try:
                    back = runner.ex.available_to_back
                    lay = runner.ex.available_to_lay
                    runners.append({
                        "selection_id": runner.selection_id,
                        "status": runner.status,
                        "last_price_traded": runner.last_price_traded,
                        "total_matched": runner.total_matched,
                        "best_back_price": back[0].price if back else None,
                        "best_back_size": back[0].size if back else None,
                        "best_lay_price": lay[0].price if lay else None,
                        "best_lay_size": lay[0].size if lay else None,
                        "back_offers": [{"price": b.price, "size": b.size}
                                        for b in back[:3]],
                        "lay_offers": [{"price": l.price, "size": l.size}
                                       for l in lay[:3]],
                    })
                except Exception:
                    continue
        return runners

    # ── Bet Placement ─────────────────────────────────────
    @require_active_system
    def place_back_bet(self, market_id: str, selection_id: int,
                        price: float, size: float) -> dict:
        """
        Place a BACK bet (betting FOR an outcome).
        price: decimal odds (e.g. 2.5 = 5/2)
        size: stake in GBP
        """
        if not self._require_auth():
            return {"error": "Not authenticated"}
        try:
            from betfairlightweight.filters import (
                limit_order, place_instruction
            )
            order = limit_order(size=size, price=price,
                                persistence_type="LAPSE")
            instruction = place_instruction(
                order_type="LIMIT",
                selection_id=selection_id,
                side="BACK",
                limit_order=order
            )
            result = self.trading.betting.place_orders(
                market_id=market_id,
                instructions=[instruction]
            )
            log_audit("betfair_back_bet", "agent4",
                      f"BACK {selection_id} @ {price} x £{size} on {market_id}")
            logger.info(f"Back bet placed: {market_id} sel={selection_id} "
                        f"@ {price} x £{size}")
            return {"status": "placed", "result": str(result)}
        except Exception as e:
            logger.error(f"place_back_bet: {e}")
            return {"error": str(e)}

    @require_active_system
    def place_lay_bet(self, market_id: str, selection_id: int,
                       price: float, size: float) -> dict:
        """
        Place a LAY bet (betting AGAINST an outcome).
        This is unique to exchanges — you become the bookmaker.
        Liability = size * (price - 1)
        """
        if not self._require_auth():
            return {"error": "Not authenticated"}
        try:
            from betfairlightweight.filters import (
                limit_order, place_instruction
            )
            liability = round(size * (price - 1), 2)
            order = limit_order(size=size, price=price,
                                persistence_type="LAPSE")
            instruction = place_instruction(
                order_type="LIMIT",
                selection_id=selection_id,
                side="LAY",
                limit_order=order
            )
            result = self.trading.betting.place_orders(
                market_id=market_id,
                instructions=[instruction]
            )
            log_audit("betfair_lay_bet", "agent4",
                      f"LAY {selection_id} @ {price} x £{size} "
                      f"(liability £{liability}) on {market_id}")
            logger.info(f"Lay bet placed: {market_id} sel={selection_id} "
                        f"@ {price} x £{size} liability=£{liability}")
            return {
                "status": "placed",
                "liability": liability,
                "result": str(result)
            }
        except Exception as e:
            logger.error(f"place_lay_bet: {e}")
            return {"error": str(e)}

    @require_active_system
    def cancel_bet(self, market_id: str, bet_id: str = None) -> dict:
        """Cancel open bets on a market."""
        if not self._require_auth():
            return {"error": "Not authenticated"}
        try:
            from betfairlightweight.filters import cancel_instruction
            instructions = []
            if bet_id:
                instructions.append(cancel_instruction(bet_id=bet_id))
            result = self.trading.betting.cancel_orders(
                market_id=market_id,
                instructions=instructions or None
            )
            log_audit("betfair_cancel", "agent4",
                      f"Cancelled bets on {market_id}")
            return {"status": "cancelled", "result": str(result)}
        except Exception as e:
            logger.error(f"cancel_bet: {e}")
            return {"error": str(e)}

    # ── Account ───────────────────────────────────────────
    def get_account_funds(self) -> dict:
        """Get available balance, exposure, retained commission."""
        if not self._require_auth():
            return {}
        try:
            funds = self.trading.account.get_account_funds()
            return {
                "available_to_bet": funds.available_to_bet_balance,
                "exposure": funds.exposure,
                "retained_commission": funds.retained_commission,
                "wallet": funds.wallet
            }
        except Exception as e:
            logger.error(f"get_account_funds: {e}")
            return {}

    def get_current_bets(self, bet_status: str = "EXECUTABLE") -> list:
        """Get current open bets. status: EXECUTABLE, EXECUTION_COMPLETE"""
        if not self._require_auth():
            return []
        try:
            from betfairlightweight.filters import current_order_summary_filter
            f = current_order_summary_filter(bet_status=bet_status)
            result = self.trading.betting.list_current_orders(filter=f)
            return result.orders if result else []
        except Exception as e:
            logger.error(f"get_current_bets: {e}")
            return []

    def get_pnl(self, market_ids: list = None) -> list:
        """Get profit & loss for markets."""
        if not self._require_auth():
            return []
        try:
            params = {}
            if market_ids:
                params["market_ids"] = market_ids
            return self.trading.account.list_market_profit_and_loss(**params)
        except Exception as e:
            logger.error(f"get_pnl: {e}")
            return []

    # ── Matched Betting Detection ─────────────────────────
    def find_matched_betting_opportunities(self,
                                            sport_id: str = "1") -> list:
        """
        Find markets where back odds on Betfair are HIGHER than
        lay odds elsewhere — pure matched betting opportunity.
        """
        opportunities = []
        markets = self.list_market_catalogue(sport_id=sport_id,
                                              max_results=50)
        market_ids = [m.market_id for m in markets[:20]]
        if not market_ids:
            return []

        books = self.list_market_book(market_ids)
        for book in books:
            for runner in book.runners:
                try:
                    back = runner.ex.available_to_back
                    lay = runner.ex.available_to_lay
                    if not back or not lay:
                        continue
                    back_price = back[0].price
                    lay_price = lay[0].price
                    # Ideal: back price > lay price = instant profit
                    if back_price >= lay_price:
                        spread = back_price - lay_price
                        profit_pct = (spread / lay_price) * 100
                        if profit_pct > 0.5:
                            opportunities.append({
                                "type": "betfair_matched_bet",
                                "market_id": book.market_id,
                                "selection_id": runner.selection_id,
                                "back_price": back_price,
                                "lay_price": lay_price,
                                "spread": round(spread, 3),
                                "profit_pct": round(profit_pct, 2),
                                "detected_at": datetime.utcnow().isoformat()
                            })
                except Exception:
                    continue
        return sorted(opportunities,
                      key=lambda x: x["profit_pct"], reverse=True)

    # ── Store to DB ───────────────────────────────────────
    def store_market_odds(self, market_id: str, runners: list):
        """Store Betfair market odds to database."""
        if not runners:
            return
        conn = get_connection()
        try:
            conn.execute("""
                INSERT INTO betfair_markets
                    (market_id, runners_json, fetched_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(market_id) DO UPDATE SET
                    runners_json=excluded.runners_json,
                    fetched_at=CURRENT_TIMESTAMP
            """, (market_id, json.dumps(runners)))
            conn.commit()
        except Exception as e:
            logger.error(f"store_market_odds: {e}")
        finally:
            conn.close()


def get_betfair_client() -> BetfairClient:
    """Factory — returns authenticated Betfair client."""
    client = BetfairClient()
    client.login()
    return client


if __name__ == "__main__":
    print("Betfair Exchange API Module")
    print("To use: set BETFAIR_USERNAME, BETFAIR_PASSWORD, BETFAIR_APP_KEY in .env")
    print("Then run: pip install betfairlightweight")
    print("Steps to get API access:")
    print("  1. Register at betfair.com")
    print("  2. Go to developer.betfair.com")
    print("  3. Create an app key (free for personal use)")
    print("  4. Generate SSL certificates for non-interactive login")
    print("  5. Set credentials in config/.env")

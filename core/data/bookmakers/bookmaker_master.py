"""
smart-alpha/core/data/bookmakers/bookmaker_master.py
Master bookmaker orchestrator — runs all bookmaker feeds together
Coordinates: Betfair, Smarkets, OddsPapi (350+ books), Goalserve (50+ books)
Feeds directly into Agent 3 (volume monitor) and Agent 4 (Kelly sizer)
"""

import logging
import threading
import time
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))
from config.settings import LOGS_DIR, MAX_DRAWDOWN_PCT
from core.database.db import get_connection, log_audit
from core.security.auth import require_active_system, is_system_active

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "bookmaker_master.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# ── Priority levels for arbitrage opportunities ────────────
PRIORITY = {
    "live_arb":         1,    # IMMEDIATE — live in-play, seconds to act
    "exchange_arb":     2,    # HIGH — Betfair/Smarkets, minutes to act
    "cross_bookmaker":  3,    # HIGH — sure bet across books
    "sharp_vs_soft":    4,    # MEDIUM — value bet, hours to act
    "value_bet":        5,    # LOW — long-term edge
}


class BookmakerMaster:
    """
    Master controller for all bookmaker data feeds.
    Runs feeds in parallel threads, aggregates opportunities,
    and feeds signals to the trading agents.
    """

    def __init__(self):
        self.betfair = None
        self.smarkets_active = False
        self.oddspapi_active = False
        self.goalserve_active = False
        self.all_opportunities = []
        self._lock = threading.Lock()

    def initialize(self):
        """Initialize all available bookmaker connections."""
        print("🎰 Initializing bookmaker connections...")

        # Betfair (exchange — full trading)
        try:
            from core.data.bookmakers.betfair import BetfairClient
            self.betfair = BetfairClient()
            if self.betfair.login():
                print("  ✅ Betfair Exchange connected")
            else:
                print("  ⚠️  Betfair — set credentials in .env")
                self.betfair = None
        except Exception as e:
            logger.warning(f"Betfair init: {e}")

        # Check other APIs
        import os
        self.smarkets_active = bool(os.getenv("SMARKETS_API_KEY"))
        self.oddspapi_active = bool(os.getenv("ODDSPAPI_API_KEY"))
        self.goalserve_active = bool(os.getenv("GOALSERVE_API_KEY"))

        print(f"  {'✅' if self.smarkets_active else '⚠️ '} Smarkets Exchange")
        print(f"  {'✅' if self.oddspapi_active else '⚠️ '} OddsPapi (350+ bookmakers)")
        print(f"  {'✅' if self.goalserve_active else '⚠️ '} Goalserve (50+ bookmakers, 1s live)")

        active = sum([
            bool(self.betfair),
            self.smarkets_active,
            self.oddspapi_active,
            self.goalserve_active
        ])
        print(f"\n  {active}/4 bookmaker feeds active\n")
        return active

    def _add_opportunity(self, opp: dict):
        """Thread-safe opportunity addition."""
        with self._lock:
            self.all_opportunities.append(opp)
            # Keep only last 1000 opportunities
            if len(self.all_opportunities) > 1000:
                self.all_opportunities = self.all_opportunities[-1000:]

    # ── Feed Runners (run in parallel threads) ────────────
    @require_active_system
    def run_betfair_feed(self, sports: list = None):
        """Run Betfair matched betting detection."""
        if not self.betfair:
            return
        if sports is None:
            sports = ["1", "2"]  # Soccer, Tennis
        try:
            for sport_id in sports:
                opps = self.betfair.find_matched_betting_opportunities(sport_id)
                for opp in opps:
                    opp["priority"] = PRIORITY["exchange_arb"]
                    self._add_opportunity(opp)
            logger.info(f"Betfair feed: found opportunities")
        except Exception as e:
            logger.error(f"Betfair feed error: {e}")

    @require_active_system
    def run_oddspapi_feed(self, sports: list = None):
        """Run OddsPapi 350-bookmaker scan."""
        if not self.oddspapi_active:
            return
        if sports is None:
            sports = ["soccer", "basketball", "tennis"]
        try:
            from core.data.bookmakers.oddspapi import full_arbitrage_scan
            results = full_arbitrage_scan(sports, max_fixtures=30)
            for opp in results.get("sure_bets", []):
                opp["priority"] = PRIORITY["cross_bookmaker"]
                self._add_opportunity(opp)
            for opp in results.get("sharp_vs_soft", []):
                opp["priority"] = PRIORITY["sharp_vs_soft"]
                self._add_opportunity(opp)
            logger.info(f"OddsPapi feed: {len(results.get('sure_bets', []))} sure bets")
        except Exception as e:
            logger.error(f"OddsPapi feed error: {e}")

    @require_active_system
    def run_goalserve_live_feed(self, sports: list = None):
        """Run Goalserve live 1-second arbitrage scanner."""
        if not self.goalserve_active:
            return
        if sports is None:
            sports = ["soccer", "basketball"]
        try:
            from core.data.bookmakers.goalserve import find_live_arbitrage
            for sport in sports:
                opps = find_live_arbitrage(sport)
                for opp in opps:
                    opp["priority"] = PRIORITY["live_arb"]
                    self._add_opportunity(opp)
            logger.info(f"Goalserve live feed completed")
        except Exception as e:
            logger.error(f"Goalserve feed error: {e}")

    @require_active_system
    def run_smarkets_feed(self):
        """Run Smarkets exchange arbitrage vs Betfair."""
        if not self.smarkets_active or not self.betfair:
            return
        try:
            from core.data.bookmakers.smarkets import get_events, get_runner_quotes
            events = get_events(sport="football", limit=20)
            logger.info(f"Smarkets feed: {len(events)} events")
        except Exception as e:
            logger.error(f"Smarkets feed error: {e}")

    @require_active_system
    def run_draftkings_nba_feed(self):
        """Run DraftKings NBA scan — value bets, arb, player props."""
        try:
            from core.data.bookmakers.draftkings import (
                find_dk_value_bets, find_dk_arbitrage,
                find_dk_player_prop_value, store_dk_opportunities
            )
            value_bets = find_dk_value_bets(min_edge_pct=2.0)
            arbs = find_dk_arbitrage()
            props = find_dk_player_prop_value()

            for opp in value_bets:
                opp["priority"] = PRIORITY["sharp_vs_soft"]
                self._add_opportunity(opp)
            for opp in arbs:
                opp["priority"] = PRIORITY["cross_bookmaker"]
                self._add_opportunity(opp)
            for opp in props:
                opp["priority"] = PRIORITY["value_bet"]
                self._add_opportunity(opp)

            total = len(value_bets) + len(arbs) + len(props)
            logger.info(f"DraftKings NBA feed: {total} opportunities")

            # Store all to DB
            store_dk_opportunities(value_bets + arbs + props)
        except Exception as e:
            logger.error(f"DraftKings NBA feed error: {e}")

    # ── Master Run ────────────────────────────────────────
    @require_active_system
    def run_all_feeds_parallel(self, sports: list = None) -> list:
        """
        Run ALL bookmaker feeds in parallel threads.
        Returns sorted list of all opportunities.
        """
        self.all_opportunities = []
        print("🎰 Running all bookmaker feeds in parallel...")

        threads = [
            threading.Thread(target=self.run_betfair_feed,
                             args=(["1", "2"],), daemon=True),
            threading.Thread(target=self.run_oddspapi_feed,
                             args=(sports,), daemon=True),
            threading.Thread(target=self.run_goalserve_live_feed,
                             args=(sports,), daemon=True),
            threading.Thread(target=self.run_smarkets_feed,
                             daemon=True),
            threading.Thread(target=self.run_draftkings_nba_feed,
                             daemon=True),
        ]

        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)  # Max 30 seconds per feed

        # Sort by priority then profit
        with self._lock:
            sorted_opps = sorted(
                self.all_opportunities,
                key=lambda x: (
                    x.get("priority", 5),
                    -(x.get("profit_pct") or x.get("net_profit_pct") or 0)
                )
            )

        # Store to DB
        self._store_all(sorted_opps)

        log_audit(
            "bookmaker_master_scan",
            "bookmaker_master",
            f"Parallel scan complete: {len(sorted_opps)} total opportunities"
        )
        print(f"  ✅ Total opportunities found: {len(sorted_opps)}")
        return sorted_opps

    def get_top_opportunities(self, n: int = 10,
                               min_profit: float = 0.5) -> list:
        """Get top N opportunities above minimum profit threshold."""
        with self._lock:
            filtered = [
                o for o in self.all_opportunities
                if (o.get("profit_pct") or
                    o.get("net_profit_pct") or 0) >= min_profit
            ]
            return sorted(
                filtered,
                key=lambda x: -(x.get("profit_pct") or
                                 x.get("net_profit_pct") or 0)
            )[:n]

    def get_live_opportunities(self) -> list:
        """Get only live in-play opportunities (highest urgency)."""
        with self._lock:
            return [o for o in self.all_opportunities
                    if o.get("priority") == PRIORITY["live_arb"] or
                    o.get("type") == "live_sports_arb"]

    def get_summary(self) -> dict:
        """Get summary stats of current opportunities."""
        with self._lock:
            total = len(self.all_opportunities)
            by_type = {}
            for opp in self.all_opportunities:
                t = opp.get("type", "unknown")
                by_type[t] = by_type.get(t, 0) + 1

            profits = [
                o.get("profit_pct") or o.get("net_profit_pct") or 0
                for o in self.all_opportunities
            ]
            return {
                "total_opportunities": total,
                "by_type": by_type,
                "max_profit_pct": max(profits) if profits else 0,
                "avg_profit_pct": sum(profits) / len(profits) if profits else 0,
                "live_count": len(self.get_live_opportunities()),
                "last_updated": datetime.utcnow().isoformat()
            }

    def _store_all(self, opportunities: list):
        """Store all opportunities to database."""
        if not opportunities:
            return
        conn = get_connection()
        stored = 0
        for opp in opportunities:
            try:
                conn.execute("""
                    INSERT INTO arbitrage_opportunities
                        (type, description, profit_pct, urgency, details, detected_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    opp.get("type", "unknown"),
                    str(opp.get("match") or opp.get("asset") or
                        opp.get("fixture_id", ""))[:200],
                    float(opp.get("profit_pct") or
                          opp.get("net_profit_pct") or 0),
                    opp.get("urgency", "medium"),
                    str(opp)[:2000],
                    opp.get("detected_at", datetime.utcnow().isoformat())
                ))
                stored += 1
            except Exception:
                continue
        conn.commit()
        conn.close()
        logger.info(f"Stored {stored} opportunities to DB.")


# ── Continuous Monitor ────────────────────────────────────
def run_continuous_bookmaker_monitor(interval: int = 60,
                                      sports: list = None):
    """
    Run bookmaker scans continuously every `interval` seconds.
    This is the main loop for Agent 3 bookmaker integration.
    """
    master = BookmakerMaster()
    master.initialize()

    print(f"📡 Continuous bookmaker monitoring started (every {interval}s)")
    print("   Press Ctrl+C to stop.\n")

    cycle = 0
    while is_system_active():
        try:
            cycle += 1
            print(f"\n--- Bookmaker Scan #{cycle} "
                  f"[{datetime.utcnow().strftime('%H:%M:%S')}] ---")
            opps = master.run_all_feeds_parallel(sports)
            summary = master.get_summary()

            if summary["total_opportunities"] > 0:
                print(f"🎯 Best opportunity: {summary['max_profit_pct']:.2f}% profit")
                top = master.get_top_opportunities(n=3)
                for o in top:
                    profit = o.get("profit_pct") or o.get("net_profit_pct") or 0
                    print(f"   • [{o.get('type')}] {profit:.2f}% — "
                          f"{str(o.get('match') or o.get('asset', ''))[:40]}")

            time.sleep(interval)

        except KeyboardInterrupt:
            print("\n👋 Bookmaker monitor stopped.")
            break
        except Exception as e:
            logger.error(f"Monitor cycle error: {e}")
            time.sleep(10)


if __name__ == "__main__":
    print("=" * 60)
    print("  SMART ALPHA — Bookmaker Master")
    print("  Betfair + Smarkets + OddsPapi + Goalserve")
    print("=" * 60)
    master = BookmakerMaster()
    active = master.initialize()
    if active > 0:
        opps = master.run_all_feeds_parallel()
        summary = master.get_summary()
        print(f"\nSummary: {summary}")
    else:
        print("\n⚠️  No API keys configured.")
        print("Set keys in config/.env to activate bookmaker feeds.")

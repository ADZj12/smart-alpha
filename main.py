"""
smart-alpha/main.py
UNIFIED ENTRY POINT — Phase 2 (Claude AI is MANUAL ONLY)

Runs:
- All 4 Polymarket agents (FREE)
- Stocks scanning system (FREE)
- Bookmaker arbitrage scanner (FREE)
- Web dashboard (FREE)
- Telegram alerts if configured (FREE)

Does NOT run automatically:
- Claude AI analysis (costs credits)

To manually get AI analysis, run:
    python claude/analyzer.py
"""

import sys
import time
import threading
from pathlib import Path

BANNER = """
╔══════════════════════════════════════════════════════════╗
║           🧠  SMART ALPHA v1.2                           ║
║      Multi-Asset AI Trading Platform                     ║
║      Mode: MANUAL CLAUDE (zero API costs)                ║
║                                                          ║
║  Agent 1: Wallet Scanner      ✅ AUTO                    ║
║  Agent 2: Timing Engine       ✅ AUTO                    ║
║  Agent 3: Volume Monitor      ✅ AUTO                    ║
║  Agent 4: Kelly Sizer         ✅ AUTO                    ║
║  Stocks System                ✅ AUTO                    ║
║  Bookmaker Arb                ✅ AUTO                    ║
║  Web Dashboard                ✅ AUTO                    ║
║  Telegram Alerts              ✅ AUTO (if configured)    ║
║                                                          ║
║  Claude AI Analysis           ⏸  MANUAL ONLY             ║
║    → Run: python claude/analyzer.py                      ║
╚══════════════════════════════════════════════════════════╝
"""


def startup_checks():
    """Validate config and initialize database on startup."""
    print(BANNER)
    print("🔧 Running startup checks...")

    try:
        from config.settings import validate_config
        validate_config()
    except EnvironmentError as e:
        print(f"❌ Config error: {e}")
        print("   Please copy config/.env.example to config/.env and fill in your keys.")
        sys.exit(1)

    try:
        from core.database.db import init_db
        init_db()
        # Try to extend if functions exist
        try:
            from core.database.db import extend_db
            extend_db()
        except (ImportError, AttributeError):
            pass
        try:
            from core.database.db import extend_db_bookmakers
            extend_db_bookmakers()
        except (ImportError, AttributeError):
            pass
        # Init paper trading tables
        try:
            from core.validation.paper_trader import init_paper_trading_table
            init_paper_trading_table()
        except (ImportError, AttributeError):
            pass
    except Exception as e:
        print(f"❌ Database error: {e}")
        sys.exit(1)

    print("✅ All startup checks passed.\n")


def run_polymarket_agents():
    """Run all 4 Polymarket agents in sequence — FREE, no Claude."""
    from core.security.auth import is_system_active
    if not is_system_active():
        print("🚨 Kill switch active — agents paused.")
        return

    print("\n🤖 Running Polymarket agent cycle...")
    try:
        from core.agents.agent1_wallet_scanner import run_agent1
        run_agent1(max_wallets=30)
    except Exception as e:
        print(f"   Agent 1 error: {e}")

    try:
        from core.agents.agent2_timing_engine import run_agent2
        run_agent2(max_wallets=20)
    except Exception as e:
        print(f"   Agent 2 error: {e}")

    try:
        from core.agents.agent3_volume_monitor import scan_once
        scan_once()
    except Exception as e:
        print(f"   Agent 3 error: {e}")

    try:
        from core.agents.agent4_kelly_sizer import run_agent4
        from config.settings import STARTING_CAPITAL
        sized = run_agent4(capital=STARTING_CAPITAL)

        # Send Telegram alerts if configured
        try:
            from alerts.telegram_alerts import send_alert
            for signal in sized[:5]:
                send_alert("signal", signal)
        except Exception:
            pass
    except Exception as e:
        print(f"   Agent 4 error: {e}")

    print("✅ Polymarket agent cycle complete.\n")


def run_stocks_scan():
    """Scan stocks for signals — FREE."""
    from core.security.auth import is_system_active
    if not is_system_active():
        return
    try:
        from core.stocks.stocks_master import StocksMaster
        from config.settings import STARTING_CAPITAL
        master = StocksMaster(capital=STARTING_CAPITAL, paper_trading=True)
        master.initialize()
        master.scan_watchlist(category="etfs")
    except Exception as e:
        print(f"   Stocks scan error: {e}")


def run_bookmaker_scan():
    """Scan bookmakers for arbitrage — FREE (with available APIs)."""
    from core.security.auth import is_system_active
    if not is_system_active():
        return
    try:
        from core.data.bookmakers.bookmaker_master import BookmakerMaster
        bm = BookmakerMaster()
        bm.initialize()
        opps = bm.run_all_feeds_parallel()

        # Alert top 3 arb opportunities
        if opps:
            try:
                from alerts.telegram_alerts import send_alert
                for opp in opps[:3]:
                    send_alert("arbitrage", opp)
            except Exception:
                pass
    except Exception as e:
        print(f"   Bookmaker scan error: {e}")


def sync_polymarket_data():
    """Sync Polymarket markets — FREE."""
    from core.security.auth import is_system_active
    if not is_system_active():
        return
    try:
        from core.data.polymarket import sync_markets
        sync_markets()
    except Exception as e:
        print(f"   Polymarket sync error: {e}")


def start_dashboard():
    """Start Flask dashboard in background thread."""
    try:
        from dashboard.app import app
        from config.settings import FLASK_PORT
        print(f"🌐 Dashboard: http://localhost:{FLASK_PORT}")
        app.run(host="0.0.0.0", port=FLASK_PORT, debug=False, use_reloader=False)
    except Exception as e:
        print(f"❌ Dashboard error: {e}")


def scheduler_loop():
    """Main scheduling loop — all FREE tasks."""
    import schedule

    # Free tasks only — no Claude
    schedule.every(1).hours.do(sync_polymarket_data)
    schedule.every(6).hours.do(run_polymarket_agents)
    schedule.every(1).hours.do(run_stocks_scan)
    schedule.every(30).minutes.do(run_bookmaker_scan)

    print("⏰ Scheduler running (all tasks are FREE — no Claude credits used):")
    print("   Every 1h  — Polymarket data sync")
    print("   Every 6h  — All 4 Polymarket agents")
    print("   Every 1h  — Stocks scan")
    print("   Every 30m — Bookmaker arbitrage scan")
    print("")
    print("💡 For Claude AI analysis, manually run:")
    print("   python claude/analyzer.py")
    print("")
    print("🚀 Smart Alpha is running. Press Ctrl+C to stop.\n")

    while True:
        try:
            schedule.run_pending()
            time.sleep(30)
        except KeyboardInterrupt:
            print("\n👋 Smart Alpha stopped.")
            sys.exit(0)


if __name__ == "__main__":
    startup_checks()

    # Initial data sync + agent run
    sync_polymarket_data()
    run_polymarket_agents()
    run_stocks_scan()
    run_bookmaker_scan()

    # Dashboard in background thread
    dashboard_thread = threading.Thread(target=start_dashboard, daemon=True)
    dashboard_thread.start()

    # Give dashboard time to start
    time.sleep(2)

    # Scheduler in main thread (blocking)
    scheduler_loop()

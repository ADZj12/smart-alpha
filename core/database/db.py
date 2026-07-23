"""
smart-alpha/core/database/db.py
Database setup — SQLite with all tables for the full system
"""

import sqlite3
import logging
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import DB_PATH, LOGS_DIR

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "database.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)


def get_connection():
    """Return a database connection."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """Initialize all database tables."""
    conn = get_connection()
    c = conn.cursor()

    # ── Agent 1: Elite Wallets ──────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS elite_wallets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wallet_address TEXT UNIQUE NOT NULL,
            total_trades INTEGER DEFAULT 0,
            winning_trades INTEGER DEFAULT 0,
            win_rate REAL DEFAULT 0.0,
            total_pnl REAL DEFAULT 0.0,
            roi_pct REAL DEFAULT 0.0,
            sharpe_score REAL DEFAULT 0.0,
            first_seen TEXT,
            last_seen TEXT,
            is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Agent 2: Timing Patterns ────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS timing_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wallet_address TEXT NOT NULL,
            market_id TEXT,
            avg_lead_minutes REAL,
            typical_trade_hour INTEGER,
            typical_trade_day TEXT,
            confidence_score REAL DEFAULT 0.0,
            sample_count INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (wallet_address) REFERENCES elite_wallets(wallet_address)
        )
    """)

    # ── Agent 3: Volume Spikes ──────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS volume_spikes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            market_question TEXT,
            spike_time TEXT,
            volume_before REAL,
            volume_after REAL,
            spike_ratio REAL,
            smart_wallet_involved INTEGER DEFAULT 0,
            wallet_address TEXT,
            alert_sent INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Agent 4: Position Sizes & Trade Log ─────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS trade_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            market_question TEXT,
            signal_source TEXT,
            signal_strength REAL,
            kelly_fraction REAL,
            recommended_size REAL,
            actual_size REAL,
            outcome TEXT,
            pnl REAL DEFAULT 0.0,
            drawdown_pct REAL DEFAULT 0.0,
            status TEXT DEFAULT 'pending',
            opened_at TEXT DEFAULT CURRENT_TIMESTAMP,
            closed_at TEXT,
            notes TEXT
        )
    """)

    # ── Polymarket Markets Cache ────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS polymarket_markets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT UNIQUE NOT NULL,
            question TEXT,
            category TEXT,
            yes_price REAL,
            no_price REAL,
            volume REAL,
            liquidity REAL,
            end_date TEXT,
            resolved INTEGER DEFAULT 0,
            outcome TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Crypto Prices Cache ─────────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS crypto_prices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            price_usd REAL,
            market_cap REAL,
            volume_24h REAL,
            change_24h REAL,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Stock/Forex Prices Cache ────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS market_prices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            asset_type TEXT,
            price REAL,
            open REAL,
            high REAL,
            low REAL,
            volume REAL,
            change_pct REAL,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Claude AI Analysis Log ──────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS ai_analysis (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analysis_type TEXT,
            input_data TEXT,
            recommendation TEXT,
            confidence REAL,
            reasoning TEXT,
            acted_on INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Public Users ────────────────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT DEFAULT 'user',
            is_active INTEGER DEFAULT 1,
            referral_code TEXT,
            referred_by TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            last_login TEXT
        )
    """)

    # ── Audit Log ───────────────────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            actor TEXT,
            description TEXT,
            ip_address TEXT,
            metadata TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── Portfolio Performance ───────────────────────────────
    c.execute("""
        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capital REAL,
            total_pnl REAL,
            daily_pnl REAL,
            win_rate REAL,
            open_positions INTEGER DEFAULT 0,
            max_drawdown REAL,
            snapshot_date TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()
    logger.info("✅ Database initialized with all tables.")
    print("✅ Database initialized successfully.")


def log_audit(event_type: str, actor: str, description: str,
              ip_address: str = None, metadata: str = None):
    """Write an entry to the audit log."""
    conn = get_connection()
    conn.execute("""
        INSERT INTO audit_log (event_type, actor, description, ip_address, metadata)
        VALUES (?, ?, ?, ?, ?)
    """, (event_type, actor, description, ip_address, metadata))
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()


def extend_db():
    """Add new tables for full API suite."""
    conn = get_connection()
    c = conn.cursor()

    # External prediction markets (Kalshi, Limitless, Opinion, Manifold)
    c.execute("""
        CREATE TABLE IF NOT EXISTS external_markets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            market_id TEXT NOT NULL,
            question TEXT,
            category TEXT,
            yes_price REAL,
            no_price REAL,
            volume REAL,
            end_date TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source, market_id)
        )
    """)

    # Arbitrage opportunities (all types)
    c.execute("""
        CREATE TABLE IF NOT EXISTS arbitrage_opportunities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL,
            description TEXT,
            profit_pct REAL,
            urgency TEXT DEFAULT 'medium',
            details TEXT,
            acted_on INTEGER DEFAULT 0,
            detected_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Sports events + odds
    c.execute("""
        CREATE TABLE IF NOT EXISTS sports_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sport TEXT,
            event_name TEXT,
            home_team TEXT,
            away_team TEXT,
            commence_time TEXT,
            bookmakers_count INTEGER,
            raw_data TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Funding rates (crypto perpetuals)
    c.execute("""
        CREATE TABLE IF NOT EXISTS funding_rates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exchange TEXT,
            symbol TEXT,
            funding_rate REAL,
            annual_rate REAL,
            next_funding_time TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # News + sentiment
    c.execute("""
        CREATE TABLE IF NOT EXISTS news_sentiment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT,
            headline TEXT,
            sentiment_score REAL,
            source TEXT,
            url TEXT,
            published_at TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()
    print("✅ Extended database tables created.")


if __name__ == "__main__":
    init_db()
    extend_db()


def extend_db_bookmakers():
    """Add bookmaker-specific tables."""
    conn = get_connection()
    c = conn.cursor()

    # Betfair markets cache
    c.execute("""
        CREATE TABLE IF NOT EXISTS betfair_markets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT UNIQUE NOT NULL,
            runners_json TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Bookmaker odds (OddsPapi + Goalserve)
    c.execute("""
        CREATE TABLE IF NOT EXISTS bookmaker_odds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fixture_id TEXT UNIQUE NOT NULL,
            sport TEXT,
            odds_json TEXT,
            bookmaker_count INTEGER DEFAULT 0,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Matched bets log
    c.execute("""
        CREATE TABLE IF NOT EXISTS matched_bets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            back_exchange TEXT,
            lay_exchange TEXT,
            event TEXT,
            back_price REAL,
            lay_price REAL,
            stake REAL,
            profit_pct REAL,
            status TEXT DEFAULT 'pending',
            placed_at TEXT DEFAULT CURRENT_TIMESTAMP,
            settled_at TEXT,
            pnl REAL DEFAULT 0.0
        )
    """)

    conn.commit()
    conn.close()
    print("✅ Bookmaker database tables created.")


if __name__ == "__main__":
    init_db()
    extend_db()
    extend_db_bookmakers()


def extend_db_stocks():
    """Add stock strategy tables."""
    conn = get_connection()
    c = conn.cursor()

    # Stock signals from all strategies
    c.execute("""
        CREATE TABLE IF NOT EXISTS stock_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            total_score REAL,
            strategies_count INTEGER,
            strategies_list TEXT,
            expected_return TEXT,
            confidence_tier TEXT,
            details TEXT,
            acted_on INTEGER DEFAULT 0,
            outcome TEXT,
            pnl REAL DEFAULT 0,
            generated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Backtest results storage
    c.execute("""
        CREATE TABLE IF NOT EXISTS backtest_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            strategy_name TEXT,
            ticker TEXT,
            start_date TEXT,
            end_date TEXT,
            total_return_pct REAL,
            annual_return_pct REAL,
            sharpe_ratio REAL,
            max_drawdown_pct REAL,
            win_rate REAL,
            total_trades INTEGER,
            run_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()
    print("✅ Stock strategy tables created.")


if __name__ == "__main__":
    init_db()
    extend_db()
    extend_db_bookmakers()
    extend_db_stocks()

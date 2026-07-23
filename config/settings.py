"""
smart-alpha/config/settings.py
Central configuration — loads all settings from .env
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file
env_path = Path(__file__).parent / ".env"
load_dotenv(dotenv_path=env_path)

# ── Anthropic ──────────────────────────────────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = "claude-sonnet-4-20250514"

# ── Data Sources ───────────────────────────────────────────
ALPHA_VANTAGE_KEY = os.getenv("ALPHA_VANTAGE_API_KEY", "")
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "")

# Polymarket (public, no key needed)
POLYMARKET_CLOB_URL = "https://clob.polymarket.com"
POLYMARKET_GAMMA_URL = "https://gamma-api.polymarket.com"

# CoinGecko (free, no key needed)
COINGECKO_URL = "https://api.coingecko.com/api/v3"

# ── Database ───────────────────────────────────────────────
DB_PATH = os.getenv("DB_PATH", "smart_alpha.db")
DB_ENCRYPTION_KEY = os.getenv("DB_ENCRYPTION_KEY", "")

# ── Security ───────────────────────────────────────────────
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", "24"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD_HASH = os.getenv("ADMIN_PASSWORD_HASH", "")

# ── Flask ──────────────────────────────────────────────────
FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "")
FLASK_ENV = os.getenv("FLASK_ENV", "development")
FLASK_PORT = int(os.getenv("FLASK_PORT", "5000"))
DEBUG = FLASK_ENV == "development"

# ── Trading ────────────────────────────────────────────────
STARTING_CAPITAL = float(os.getenv("STARTING_CAPITAL", "100.0"))
MAX_DRAWDOWN_PCT = float(os.getenv("MAX_DRAWDOWN_PCT", "1.4"))
KELLY_FRACTION = float(os.getenv("KELLY_FRACTION", "0.25"))
SIGNAL_DELAY_MINUTES = int(os.getenv("SIGNAL_DELAY_MINUTES", "15"))
TRACKED_TRADERS = 678

# ── Alerts ─────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ── Payments ───────────────────────────────────────────────
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_PUBLISHABLE_KEY = os.getenv("STRIPE_PUBLISHABLE_KEY", "")

# ── Paths ──────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent.parent
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)

# ── Validation ─────────────────────────────────────────────
REQUIRED_KEYS = ["ANTHROPIC_API_KEY", "JWT_SECRET", "FLASK_SECRET_KEY", "DB_ENCRYPTION_KEY"]

def validate_config():
    """Check all required environment variables are set."""
    missing = [k for k in REQUIRED_KEYS if not os.getenv(k)]
    if missing:
        raise EnvironmentError(f"Missing required environment variables: {', '.join(missing)}")
    print("✅ Configuration validated successfully.")

if __name__ == "__main__":
    validate_config()

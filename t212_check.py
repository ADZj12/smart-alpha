"""Trading 212 API connection check for SmartAlpha.

Reads T212_API_KEY, T212_API_SECRET and T212_ENV (demo or live) from
config/.env (or a root .env, or real environment variables), then calls
the account info and cash endpoints. Defaults to the demo environment.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

BASE_URLS = {
    "demo": "https://demo.trading212.com/api/v0",
    "live": "https://live.trading212.com/api/v0",
}
TIMEOUT_SECONDS = 15


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE pairs from a .env file without overriding real env vars."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def get_config() -> tuple[str, str, str]:
    here = Path(__file__).resolve().parent
    load_env_file(here / "config" / ".env")  # SmartAlpha keeps secrets in config\.env
    load_env_file(here / ".env")
    key = os.environ.get("T212_API_KEY", "")
    secret = os.environ.get("T212_API_SECRET", "")
    env = os.environ.get("T212_ENV", "demo").lower()

    missing = [name for name, val in (("T212_API_KEY", key), ("T212_API_SECRET", secret)) if not val]
    if missing:
        sys.exit(f"Missing in config/.env: {', '.join(missing)}")
    if env not in BASE_URLS:
        sys.exit("T212_ENV must be 'demo' or 'live'")
    return key, secret, env


def call(session: requests.Session, base: str, path: str) -> dict:
    resp = session.get(f"{base}{path}", timeout=TIMEOUT_SECONDS)
    if resp.status_code == 401:
        sys.exit("401 Unauthorized: wrong key/secret, or key belongs to the other environment (demo vs live).")
    if resp.status_code == 403:
        sys.exit(f"403 Forbidden on {path}: this key lacks the permission scope for it.")
    if resp.status_code == 429:
        sys.exit("429 Rate limited: wait a minute and retry.")
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    key, secret, env = get_config()
    base = BASE_URLS[env]

    with requests.Session() as session:
        session.auth = (key, secret)  # HTTP Basic: key as username, secret as password
        info = call(session, base, "/equity/account/info")
        cash = call(session, base, "/equity/account/cash")

    print(f"Connected to Trading 212 ({env.upper()})")
    print(f"Account ID: {info.get('id')}  Currency: {info.get('currencyCode')}")
    for field in ("free", "total", "invested", "ppl", "result"):
        if field in cash:
            print(f"{field:>9}: {cash[field]}")


if __name__ == "__main__":
    main()
"""
smart-alpha/alerts/telegram_alerts.py
Telegram Alert System — Instant notifications for critical signals

Setup:
1. Message @BotFather on Telegram → /newbot → save bot token
2. Message your bot once → get chat ID from https://api.telegram.org/bot<TOKEN>/getUpdates
3. Add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to .env
"""

import os
import logging
import requests
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))
from config.settings import LOGS_DIR, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from core.database.db import get_connection, log_audit

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "telegram.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TELEGRAM_URL = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


def send_message(text: str, parse_mode: str = "HTML",
                  disable_notification: bool = False) -> bool:
    """
    Send a Telegram message.
    parse_mode: 'HTML' or 'Markdown'
    Returns True on success.
    """
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.warning("Telegram not configured. Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID")
        return False
    try:
        r = requests.post(
            f"{TELEGRAM_URL}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": text,
                "parse_mode": parse_mode,
                "disable_notification": disable_notification
            },
            timeout=10
        )
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        logger.error(f"Telegram send: {e}")
        return False


# ══════════════════════════════════════════════════════════
# ALERT TEMPLATES
# ══════════════════════════════════════════════════════════
def alert_signal(signal: dict) -> bool:
    """Send a signal alert."""
    urgency_icon = {
        "critical": "🚨🚨🚨",
        "high":     "🚨",
        "medium":   "⚠️",
        "low":      "ℹ️"
    }.get(signal.get("urgency", "medium"), "ℹ️")

    text = f"""{urgency_icon} <b>NEW SIGNAL</b>

<b>Type:</b> {signal.get('signal_type', '-')}
<b>Market:</b> {signal.get('market_id', '-')[:30]}
<b>Confidence:</b> {signal.get('confidence', 0)*100:.0f}%
<b>Expected edge:</b> {signal.get('expected_edge', 0)*100:.2f}%

<b>Position size:</b> ${signal.get('position_size_usd', 0):,.2f}
<b>Max loss:</b> ${signal.get('max_loss', 0):,.2f}

<b>Agents:</b> {', '.join(signal.get('source_agents', []))}
<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_arbitrage(opp: dict) -> bool:
    """Send an arbitrage opportunity alert."""
    profit = opp.get("profit_pct") or opp.get("net_profit_pct") or 0

    text = f"""💰 <b>ARBITRAGE OPPORTUNITY</b>

<b>Type:</b> {opp.get('type', '-')}
<b>Profit:</b> {profit:.2f}%
<b>Urgency:</b> {opp.get('urgency', 'medium').upper()}

{opp.get('description', '')[:200]}

<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_volume_spike(spike: dict) -> bool:
    """Alert on detected volume spike."""
    smart_money = "🎯 <b>SMART MONEY INVOLVED</b>" if spike.get("smart_wallet_involved") else ""

    text = f"""📈 <b>VOLUME SPIKE DETECTED</b>

<b>Market:</b> {spike.get('market_question', spike.get('market_id', '-'))[:50]}
<b>Spike:</b> {spike.get('spike_ratio', 0):.1f}x normal
<b>Volume:</b> ${spike.get('volume_after', 0):,.0f}

{smart_money}

<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_trade_executed(trade: dict) -> bool:
    """Alert when a trade is executed."""
    text = f"""✅ <b>TRADE EXECUTED</b>

<b>{trade.get('action', 'BUY')}</b> {trade.get('shares', 0)} {trade.get('symbol', '-')} @ ${trade.get('entry_price', 0):.2f}

<b>Stop:</b> ${trade.get('stop_loss', 0):.2f}
<b>Target:</b> ${trade.get('take_profit', 0):.2f}

<b>Strategy:</b> {trade.get('strategy', '-')}

<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_trade_closed(trade: dict) -> bool:
    """Alert when a trade closes."""
    pnl = trade.get("net_pnl", 0)
    icon = "💚" if pnl > 0 else "❤️"

    text = f"""{icon} <b>TRADE CLOSED</b>

<b>{trade.get('symbol', '-')}</b> ({trade.get('strategy', '-')})
Entry: ${trade.get('entry_price', 0):.2f} → Exit: ${trade.get('exit_price', 0):.2f}

<b>Net P&L:</b> ${pnl:+.2f} ({trade.get('return_pct', 0):+.2f}%)
<b>Held:</b> {trade.get('holding_days', 0)} days
<b>Exit:</b> {trade.get('exit_reason', '-')}

<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_drawdown_warning(drawdown_pct: float, capital: float) -> bool:
    """Warn when approaching drawdown limit."""
    text = f"""⚠️ <b>DRAWDOWN WARNING</b>

Portfolio drawdown: <b>{drawdown_pct:.2f}%</b>
Current capital: ${capital:,.2f}

Getting close to kill switch threshold.
Review positions.

<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_kill_switch(reason: str) -> bool:
    """Critical alert: kill switch activated."""
    text = f"""🚨🚨🚨 <b>KILL SWITCH ACTIVATED</b>

<b>Reason:</b> {reason}

All automated trading has been HALTED.
Log in to dashboard to review.

<i>{datetime.utcnow().strftime('%H:%M:%S UTC')}</i>"""
    return send_message(text)


def alert_daily_summary(summary: dict) -> bool:
    """Send end-of-day summary."""
    pnl = summary.get("daily_pnl", 0)
    icon = "🟢" if pnl > 0 else ("🔴" if pnl < 0 else "⚪")

    text = f"""{icon} <b>DAILY SUMMARY</b>

<b>Equity:</b> ${summary.get('current_equity', 0):,.2f}
<b>Daily P&L:</b> ${pnl:+.2f}
<b>Total P&L:</b> ${summary.get('total_pnl', 0):+.2f} ({summary.get('total_return_pct', 0):+.2f}%)

<b>Trades today:</b> {summary.get('trades_today', 0)}
<b>Open positions:</b> {summary.get('open_positions', 0)}
<b>Drawdown:</b> {summary.get('current_drawdown_pct', 0):.2f}%

<i>{datetime.utcnow().strftime('%Y-%m-%d')}</i>"""
    return send_message(text, disable_notification=True)


# ══════════════════════════════════════════════════════════
# ALERT DISPATCHER — Route alerts by type
# ══════════════════════════════════════════════════════════
class AlertDispatcher:
    """Sends alerts and prevents spam by rate-limiting duplicates."""

    def __init__(self):
        self.sent_recently = {}
        self.duplicate_window_seconds = 300  # 5 min

    def _is_duplicate(self, key: str) -> bool:
        now = datetime.utcnow().timestamp()
        last = self.sent_recently.get(key, 0)
        if now - last < self.duplicate_window_seconds:
            return True
        self.sent_recently[key] = now
        return False

    def dispatch(self, alert_type: str, data: dict) -> bool:
        """
        Route alert to appropriate handler.
        alert_type: signal, arb, spike, trade_open, trade_close,
                    drawdown, kill_switch, daily_summary
        """
        key = f"{alert_type}:{data.get('market_id') or data.get('symbol') or ''}"
        if self._is_duplicate(key):
            return False

        handler_map = {
            "signal": alert_signal,
            "arbitrage": alert_arbitrage,
            "spike": alert_volume_spike,
            "trade_open": alert_trade_executed,
            "trade_close": alert_trade_closed,
            "drawdown": lambda d: alert_drawdown_warning(
                d.get("drawdown_pct", 0), d.get("capital", 0)),
            "kill_switch": lambda d: alert_kill_switch(d.get("reason", "-")),
            "daily_summary": alert_daily_summary,
        }

        handler = handler_map.get(alert_type)
        if not handler:
            logger.warning(f"Unknown alert type: {alert_type}")
            return False

        success = handler(data)
        if success:
            log_audit("telegram_alert", "alerts", f"Sent {alert_type}")
        return success


# ══════════════════════════════════════════════════════════
# INSTANCE
# ══════════════════════════════════════════════════════════
DISPATCHER = AlertDispatcher()


def send_alert(alert_type: str, data: dict) -> bool:
    """Public entry point — send an alert."""
    return DISPATCHER.dispatch(alert_type, data)


if __name__ == "__main__":
    print("=" * 60)
    print("  TELEGRAM ALERT SYSTEM")
    print("=" * 60)
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        print("✅ Telegram configured — sending test message")
        success = send_message("🧠 Smart Alpha test message — connection works!")
        print(f"Result: {'✅ Sent' if success else '❌ Failed'}")
    else:
        print("⚠️  Telegram not configured.")
        print("\nSetup steps:")
        print("  1. Open Telegram, message @BotFather")
        print("  2. Send /newbot, follow prompts")
        print("  3. Save the bot token")
        print("  4. Message your new bot (say hi)")
        print("  5. Visit https://api.telegram.org/bot<TOKEN>/getUpdates")
        print("  6. Find your chat_id in the response")
        print("  7. Add both to config/.env:")
        print("     TELEGRAM_BOT_TOKEN=...")
        print("     TELEGRAM_CHAT_ID=...")

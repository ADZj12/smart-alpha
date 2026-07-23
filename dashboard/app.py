"""
smart-alpha/dashboard/app.py
Flask Web Dashboard — See everything in one place

Displays:
- Portfolio equity & performance
- Open positions across all markets
- Recent signals from all agents
- Arbitrage opportunities
- Claude AI daily summary
- Kill switch control
"""

import logging
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, jsonify, request

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))
from config.settings import (
    LOGS_DIR, FLASK_SECRET_KEY, FLASK_PORT, DEBUG, STARTING_CAPITAL
)
from core.database.db import get_connection
from core.security.auth import (
    is_system_active, activate_kill_switch, deactivate_kill_switch,
    rate_limit
)

logger = logging.getLogger(__name__)

app = Flask(__name__,
            template_folder=str(Path(__file__).parent / "templates"),
            static_folder=str(Path(__file__).parent / "static"))
app.secret_key = FLASK_SECRET_KEY or "dev-secret-change-me"


# ══════════════════════════════════════════════════════════
# PAGES
# ══════════════════════════════════════════════════════════
@app.route("/")
def index():
    return render_template("dashboard.html")


# ══════════════════════════════════════════════════════════
# API ENDPOINTS
# ══════════════════════════════════════════════════════════
@app.route("/api/status")
@rate_limit(limit=60, window=60)
def api_status():
    """System status: active/killed, uptime, capital."""
    return jsonify({
        "system_active": is_system_active(),
        "timestamp": datetime.utcnow().isoformat(),
        "starting_capital": STARTING_CAPITAL,
    })


@app.route("/api/portfolio")
@rate_limit(limit=60, window=60)
def api_portfolio():
    """Portfolio snapshot: equity, PnL, drawdown."""
    conn = get_connection()
    snapshot = conn.execute("""
        SELECT * FROM paper_portfolio
        ORDER BY snapshot_at DESC LIMIT 1
    """).fetchone()
    trades_open = conn.execute("""
        SELECT COUNT(*) as cnt FROM paper_trades WHERE status = 'open'
    """).fetchone()
    trades_closed = conn.execute("""
        SELECT COUNT(*) as cnt, SUM(pnl) as total_pnl
        FROM paper_trades WHERE status = 'closed'
    """).fetchone()
    conn.close()

    return jsonify({
        "current_equity": snapshot["equity"] if snapshot else STARTING_CAPITAL,
        "total_pnl": snapshot["total_pnl"] if snapshot else 0,
        "current_drawdown_pct": snapshot["current_drawdown_pct"] if snapshot else 0,
        "max_drawdown_pct": snapshot["max_drawdown_pct"] if snapshot else 0,
        "open_positions": trades_open["cnt"] if trades_open else 0,
        "closed_trades": trades_closed["cnt"] if trades_closed else 0,
        "total_closed_pnl": trades_closed["total_pnl"] if trades_closed else 0,
    })


@app.route("/api/positions")
@rate_limit(limit=60, window=60)
def api_positions():
    """Currently open positions."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM paper_trades
        WHERE status = 'open'
        ORDER BY opened_at DESC LIMIT 50
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/signals")
@rate_limit(limit=60, window=60)
def api_signals():
    """Recent signals from all agents."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM trade_log
        WHERE opened_at >= datetime('now', '-24 hours')
        ORDER BY opened_at DESC LIMIT 100
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/arbitrage")
@rate_limit(limit=60, window=60)
def api_arbitrage():
    """Recent arbitrage opportunities."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM arbitrage_opportunities
        WHERE detected_at >= datetime('now', '-2 hours')
        ORDER BY profit_pct DESC LIMIT 25
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/elite-wallets")
@rate_limit(limit=60, window=60)
def api_elite_wallets():
    """Top elite wallets from Agent 1."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT wallet_address, win_rate, roi_pct, sharpe_score, total_trades
        FROM elite_wallets
        WHERE is_active = 1
        ORDER BY sharpe_score DESC LIMIT 20
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/volume-spikes")
@rate_limit(limit=60, window=60)
def api_spikes():
    """Recent volume spikes."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM volume_spikes
        WHERE spike_time >= datetime('now', '-6 hours')
        ORDER BY spike_ratio DESC LIMIT 20
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/summary")
@rate_limit(limit=10, window=60)
def api_summary():
    """Claude AI daily summary."""
    conn = get_connection()
    row = conn.execute("""
        SELECT * FROM ai_analysis
        WHERE analysis_type = 'daily_summary'
        ORDER BY created_at DESC LIMIT 1
    """).fetchone()
    conn.close()

    if not row:
        return jsonify({"summary": "No summary yet. Run: python claude/analyzer.py"})

    import json
    try:
        rec = json.loads(row["recommendation"])
        text = rec.get("text", "")
    except Exception:
        text = row["recommendation"]
    return jsonify({
        "summary": text,
        "generated_at": row["created_at"]
    })


@app.route("/api/kill-switch", methods=["POST"])
def api_kill_switch():
    """Emergency kill switch endpoint."""
    action = request.json.get("action")
    if action == "activate":
        activate_kill_switch("Dashboard-initiated")
        return jsonify({"status": "killed", "message": "All trading halted"})
    elif action == "deactivate":
        deactivate_kill_switch()
        return jsonify({"status": "active", "message": "Trading resumed"})
    return jsonify({"error": "Invalid action"}), 400


@app.route("/api/audit-log")
@rate_limit(limit=30, window=60)
def api_audit_log():
    """Recent audit events."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM audit_log
        ORDER BY created_at DESC LIMIT 50
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


if __name__ == "__main__":
    print("=" * 60)
    print("  SMART ALPHA DASHBOARD")
    print(f"  Open: http://localhost:{FLASK_PORT}")
    print("=" * 60)
    app.run(host="0.0.0.0", port=FLASK_PORT, debug=DEBUG)

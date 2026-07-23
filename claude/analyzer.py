"""
smart-alpha/claude/analyzer.py
Claude AI Analysis Brain — The Signal Synthesizer

Takes signals from all agents/engines (Polymarket, stocks, crypto, bookmakers)
and asks Claude to:
1. Identify cross-market patterns
2. Assess conviction level
3. Generate plain-English rationale
4. Rank opportunities
5. Flag risks

This is where multiple data streams become one coherent view.
"""

import os
import json
import logging
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))
from config.settings import LOGS_DIR, ANTHROPIC_API_KEY, CLAUDE_MODEL
from core.database.db import get_connection, log_audit

load_dotenv("config/.env")
logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "claude_analyzer.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)


class ClaudeAnalyzer:
    """Wrapper around the Anthropic API for market analysis."""

    def __init__(self):
        self.api_key = ANTHROPIC_API_KEY
        self.model = "claude-sonnet-4-5"
        self.client = None
        if self.api_key:
            try:
                from anthropic import Anthropic
                self.client = Anthropic(api_key=self.api_key)
            except ImportError:
                logger.error("Run: pip install anthropic")

    def _call(self, prompt: str, system: str = None,
               max_tokens: int = 2000) -> str:
        """Make a Claude API call. Returns text response."""
        if not self.client:
            return ""
        try:
            msg = self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system or "You are a quantitative trading analyst.",
                messages=[{"role": "user", "content": prompt}]
            )
            return msg.content[0].text
        except Exception as e:
            logger.error(f"Claude API error: {e}")
            return ""

    def _call_json(self, prompt: str, system: str = None) -> dict:
        """Call Claude and parse JSON response."""
        response = self._call(
            prompt + "\n\nRespond ONLY with valid JSON. No preamble, no markdown fences.",
            system
        )
        if not response:
            return {}
        # Strip potential fences
        response = response.strip()
        if response.startswith("```"):
            response = response.split("```")[1]
            if response.startswith("json"):
                response = response[4:]
        try:
            return json.loads(response.strip())
        except json.JSONDecodeError as e:
            logger.error(f"JSON parse error: {e} — response: {response[:200]}")
            return {}

    # ── Signal Analysis ──────────────────────────────
    def analyze_signal(self, signal: dict) -> dict:
        """
        Analyze a single trading signal.
        Returns: {conviction, rationale, risks, recommendation, key_factors}
        """
        prompt = f"""Analyze this trading signal and provide structured assessment.

SIGNAL DATA:
{json.dumps(signal, indent=2, default=str)}

Provide analysis with:
- conviction: 0-100 (how strongly do the fundamentals + technicals support this)
- rationale: 2-3 sentences on why this signal is/isn't compelling
- risks: list of 2-4 key risks
- recommendation: "BUY" / "SKIP" / "WATCH"
- key_factors: list of 2-4 factors driving the recommendation
- position_size_adjustment: -50 to +50 (% adjustment to Kelly-suggested size)

Format as JSON."""
        return self._call_json(prompt)

    # ── Cross-Market Pattern Detection ────────────────
    def find_cross_market_patterns(self, signals_by_asset: dict) -> dict:
        """
        Detect correlations across asset classes.
        signals_by_asset: {asset_class: [signals]}
        Returns detected cross-market themes.
        """
        prompt = f"""You're a macro strategist. Analyze these signals from different markets
and identify cross-market themes, correlations, or macro narratives.

SIGNALS BY MARKET:
{json.dumps(signals_by_asset, indent=2, default=str)[:6000]}

Identify:
- macro_theme: 1-2 sentence dominant narrative
- correlations: list of related signals across markets
- risk_off_indicators: signals suggesting flight to safety
- risk_on_indicators: signals suggesting risk appetite
- unified_recommendation: overall stance (defensive/balanced/aggressive)
- top_3_opportunities: highest-conviction signals across markets

Format as JSON."""
        return self._call_json(prompt)

    # ── Portfolio Optimization ────────────────────────
    def optimize_portfolio(self, opportunities: list,
                             capital: float, risk_profile: str = "moderate") -> dict:
        """
        Given a list of opportunities and capital, ask Claude to allocate.
        """
        prompt = f"""Portfolio allocation for ${capital:,.2f} with {risk_profile} risk profile.

AVAILABLE OPPORTUNITIES:
{json.dumps(opportunities[:20], indent=2, default=str)}

Constraints:
- Max 1.4% capital risked per position
- Diversify across asset classes
- Fractional Kelly (0.25x) sizing
- Keep 20% cash reserve

Provide:
- allocations: list of {{market_id, asset_class, size_usd, rationale}}
- cash_reserve_usd: how much to keep in cash
- total_expected_return_pct: forecast
- max_expected_drawdown_pct: worst case
- diversification_score: 0-100
- summary: 1 paragraph overview

Format as JSON."""
        return self._call_json(prompt)

    # ── Risk Assessment ───────────────────────────────
    def assess_portfolio_risk(self, open_positions: list,
                                market_conditions: dict) -> dict:
        """Evaluate current portfolio risk."""
        prompt = f"""Assess portfolio risk given current positions and market conditions.

OPEN POSITIONS:
{json.dumps(open_positions[:20], indent=2, default=str)}

MARKET CONDITIONS:
{json.dumps(market_conditions, indent=2, default=str)}

Provide:
- risk_level: "low" / "moderate" / "high" / "critical"
- concentration_risk: 0-100
- correlation_risk: 0-100
- market_risk: 0-100
- warnings: list of specific concerns
- actions: list of recommended actions (reduce/hold/hedge/etc.)

Format as JSON."""
        return self._call_json(prompt)

    # ── Market Commentary ─────────────────────────────
    def daily_market_summary(self, data_snapshot: dict) -> str:
        """Generate human-readable daily summary."""
        prompt = f"""Write a concise daily market summary (max 200 words) for a
retail trader based on this data snapshot.

DATA:
{json.dumps(data_snapshot, indent=2, default=str)[:4000]}

Cover: key movers, notable signals, risks to watch, one actionable insight.
Write in plain English, no jargon dumps."""
        return self._call(prompt)


# ══════════════════════════════════════════════════════════
# CONVENIENCE FUNCTIONS
# ══════════════════════════════════════════════════════════
def analyze_agent4_signals(sized_signals: list, capital: float) -> dict:
    """Feed Agent 4 output to Claude for final review."""
    analyzer = ClaudeAnalyzer()
    if not analyzer.client:
        return {"error": "Claude API not configured"}

    print("🧠 Claude analyzing Agent 4 signals...")
    analysis = analyzer.optimize_portfolio(
        opportunities=sized_signals,
        capital=capital,
        risk_profile="moderate"
    )
    _store_analysis("portfolio_allocation", sized_signals, analysis)
    return analysis


def get_daily_summary(all_data: dict) -> str:
    """Get Claude's daily summary of the whole system."""
    analyzer = ClaudeAnalyzer()
    if not analyzer.client:
        return "Claude API not configured. Set ANTHROPIC_API_KEY in .env"
    summary = analyzer.daily_market_summary(all_data)
    _store_analysis("daily_summary", all_data, {"text": summary})
    return summary


def _store_analysis(analysis_type: str, input_data: dict, output: dict):
    """Log Claude analysis to database."""
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO ai_analysis
                (analysis_type, input_data, recommendation,
                 confidence, reasoning)
            VALUES (?, ?, ?, ?, ?)
        """, (
            analysis_type,
            json.dumps(input_data, default=str)[:5000],
            json.dumps(output, default=str)[:5000],
            output.get("conviction", 0) / 100 if isinstance(output, dict) else 0,
            output.get("rationale", "")[:1000] if isinstance(output, dict) else ""
        ))
        conn.commit()
    except Exception as e:
        logger.error(f"_store_analysis: {e}")
    finally:
        conn.close()


if __name__ == "__main__":
    print("=" * 60)
    print("  CLAUDE AI ANALYSIS BRAIN")
    print("=" * 60)
    analyzer = ClaudeAnalyzer()
    if analyzer.client:
        print("✅ Claude API connected")
        test = analyzer.analyze_signal({
            "market_id": "test",
            "signal_type": "volume_spike_with_smart_money",
            "confidence": 0.75,
            "expected_edge": 0.08,
            "urgency": "high"
        })
        print(f"\nTest analysis:\n{json.dumps(test, indent=2)}")
    else:
        print("⚠️  Set ANTHROPIC_API_KEY in .env")

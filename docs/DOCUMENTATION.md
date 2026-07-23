# SMART ALPHA — Project Documentation
> Auto-updated as we build. Last updated: 2026-04-26

---

## Table of Contents
1. [Project Overview](#project-overview)
2. [Architecture](#architecture)
3. [Agents](#agents)
4. [Security](#security)
5. [Data Sources](#data-sources)
6. [Database Schema](#database-schema)
7. [Setup & Installation](#setup--installation)
8. [Environment Variables](#environment-variables)
9. [Monetization Strategy](#monetization-strategy)
10. [Deployment Guide](#deployment-guide)
11. [Changelog](#changelog)
12. [Roadmap](#roadmap)

---

## Project Overview

**Smart Alpha** is a fully automated AI-powered quant trading and signal platform built on top of Polymarket prediction markets, crypto, stocks, forex, and sports data.

**Goals:**
- Trade personally using $100 seed capital, compounding daily
- Deploy a public platform for copy trading and signal following
- Generate $5,000–$10,000/month without subscriptions
- Use 4 specialized AI agents to identify, time, monitor, and size positions

**Owner:** Private  
**Stack:** Python, SQLite → PostgreSQL, Flask, Claude AI (Anthropic), Deployed on Hetzner VPS  
**Target Launch:** 30 days from project start

---

## Architecture

```
Data Sources
├── Polymarket (prediction markets) — public API, no key
├── CoinGecko (crypto) — public API, no key
├── Alpha Vantage (stocks/forex) — free API key required
├── The Odds API (sports) — free tier API key required
└── [Future] Broker APIs for execution

          ↓

Core Engine
├── Agent 1: Elite Wallet Scanner
├── Agent 2: Timing Reverse Engineer
├── Agent 3: Volume Spike Monitor
└── Agent 4: Kelly Position Sizer

          ↓

Storage Layer
└── SQLite Database (local) → PostgreSQL (production)

          ↓

AI Analysis
└── Claude (Anthropic) — pattern analysis, recommendations

          ↓

Output Layer
├── Personal Dashboard (Flask, local)
├── Public Platform (Flask, VPS)
├── Telegram Alerts
└── Trade Execution Layer
```

---

## Agents

### Agent 1 — Elite Wallet Scanner
**File:** `core/agents/agent1_wallet_scanner.py`  
**Purpose:** Scans Polymarket traders and identifies wallets with consistently high win rates.

**Inputs:**
- Polymarket leaderboard (top traders)
- Wallet trade histories

**Process:**
1. Fetch top traders from Polymarket Gamma API
2. Pull each wallet's trade history (up to 200 trades)
3. Calculate: win rate, ROI, total PnL, Sharpe-like score
4. Filter wallets meeting elite thresholds

**Elite Thresholds:**
- Minimum 20 trades
- Win rate ≥ 60%
- ROI ≥ 15%
- Sharpe score ≥ 1.0

**Outputs:** Elite wallet watchlist stored in `elite_wallets` table

---

### Agent 2 — Timing Reverse Engineer
**File:** `core/agents/agent2_timing_engine.py` *(in progress)*  
**Purpose:** Analyzes WHEN elite wallets trade relative to market movements.

**Inputs:** Elite wallet list from Agent 1, trade timestamps

**Process:**
1. Pull timestamped trades for each elite wallet
2. Detect patterns: hour of day, day of week, lead time before resolution
3. Score pattern confidence

**Outputs:** Timing signals per wallet stored in `timing_patterns` table

---

### Agent 3 — Volume Spike Monitor
**File:** `core/agents/agent3_volume_monitor.py` *(in progress)*  
**Purpose:** Watches order book in real time for unusual volume activity.

**Inputs:** Polymarket CLOB order book, elite wallet list

**Process:**
1. Poll order books every 60 seconds
2. Calculate spike ratio vs rolling average
3. Cross-reference with elite wallet activity
4. Trigger alert if spike + smart money detected

**Outputs:** Volume spike alerts in `volume_spikes` table + Telegram alerts

---

### Agent 4 — Kelly Position Sizer
**File:** `core/agents/agent4_kelly_sizer.py` *(in progress)*  
**Purpose:** Calculates optimal position size using Kelly Criterion with drawdown cap.

**Inputs:** Signals from Agents 1–3, current portfolio value

**Parameters:**
- Kelly fraction: 0.25 (fractional Kelly for safety)
- Max drawdown cap: 1.4% per position
- Portfolio spread: 678 tracked positions

**Formula:** `Kelly% = (bp - q) / b` where b=odds, p=win probability, q=loss probability

**Outputs:** Position size recommendation per signal

---

## Security

### Layers
1. **Cloudflare** — DDoS protection, hides server IP
2. **HTTPS/SSL** — Let's Encrypt, encrypted transport
3. **Rate Limiting** — 100 requests/minute per IP
4. **JWT Auth** — 24-hour tokens, role-based (user/admin)
5. **Input Validation** — all inputs sanitized, SQL injection prevented
6. **Encrypted DB** — sensitive fields encrypted with Fernet
7. **Audit Log** — all agent actions and trades logged
8. **Kill Switch** — one command halts all agents immediately
9. **.env Secrets** — no keys in code, never committed to git
10. **Backup System** — automated daily backups

### Files
```
core/security/
└── auth.py    — JWT, bcrypt, rate limiting, encryption, kill switch
```

---

## Data Sources

| Source | Type | Key Required | URL |
|--------|------|-------------|-----|
| Polymarket CLOB | Order book, real-time | No | https://clob.polymarket.com |
| Polymarket Gamma | Markets, trades, history | No | https://gamma-api.polymarket.com |
| CoinGecko | Crypto prices | No | https://api.coingecko.com/api/v3 |
| Alpha Vantage | Stocks, forex | Yes (free) | https://www.alphavantage.co |
| The Odds API | Sports odds | Yes (free) | https://the-odds-api.com |

---

## Database Schema

### Tables

| Table | Purpose |
|-------|---------|
| `elite_wallets` | Agent 1 watchlist of top performing wallets |
| `timing_patterns` | Agent 2 timing signals per wallet |
| `volume_spikes` | Agent 3 detected volume anomalies |
| `trade_log` | All trade decisions and outcomes |
| `polymarket_markets` | Cached market data |
| `crypto_prices` | Cached crypto price data |
| `market_prices` | Cached stock/forex data |
| `ai_analysis` | Claude AI recommendations log |
| `users` | Public platform users |
| `audit_log` | System-wide event log |
| `portfolio_snapshots` | Daily portfolio performance snapshots |

---

## Setup & Installation

### Requirements
- Windows 10/11, i7, 32GB RAM, 500GB drive
- Python 3.11+
- pip packages (see requirements.txt)

### Steps

```bash
# 1. Clone or create the project folder
cd C:\Users\YourName\
mkdir smart-alpha && cd smart-alpha

# 2. Create virtual environment
python -m venv venv
venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set up config
copy config\.env.example config\.env
# Edit config\.env with your API keys

# 5. Initialize database
python core/database/db.py

# 6. Test Polymarket connection
python core/data/polymarket.py

# 7. Run Agent 1
python core/agents/agent1_wallet_scanner.py

# 8. Start dashboard
python dashboard/app.py
```

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `ANTHROPIC_API_KEY` | ✅ Yes | Claude AI API key |
| `ALPHA_VANTAGE_API_KEY` | ✅ Yes | Stock/forex data |
| `ODDS_API_KEY` | ✅ Yes | Sports odds data |
| `DB_ENCRYPTION_KEY` | ✅ Yes | Database encryption |
| `JWT_SECRET` | ✅ Yes | Token signing secret |
| `FLASK_SECRET_KEY` | ✅ Yes | Flask session secret |
| `TELEGRAM_BOT_TOKEN` | Optional | Alert notifications |
| `STRIPE_SECRET_KEY` | Optional | Payment processing |

---

## Monetization Strategy

**Target:** $5,000–$10,000/month without subscriptions

| Stream | Mechanism | Timeline |
|--------|-----------|----------|
| Personal trading | Compound $100 with Agent 4 sizing | Week 2+ |
| Polymarket referrals | Share referral link, earn per signup | Week 1+ |
| Exchange referrals | Binance/Bybit $50–200 per referral | Week 1+ |
| Copy trading fees | $2–5 per copied trade | Month 2+ |
| Performance fees | 20% of user profits | Month 2+ |
| API access | Per-call billing to developers | Month 3+ |
| Telegram channel | Premium signal channel | Month 2+ |

---

## Deployment Guide

*(To be completed in Phase 4)*

- VPS: Hetzner CX21 (~$5–10/month)
- OS: Ubuntu 22.04
- Web server: Nginx + Gunicorn
- SSL: Let's Encrypt (Certbot)
- DNS + DDoS: Cloudflare (free)
- Process manager: systemd or PM2
- Database: SQLite → PostgreSQL migration

---

## Changelog

### 2026-04-26 — Project Kickoff
- ✅ Defined full system architecture
- ✅ Defined 4 agent system
- ✅ Defined security architecture
- ✅ Defined monetization strategy
- ✅ Created project folder structure
- ✅ Built `config/settings.py` — central config loader
- ✅ Built `config/.env.example` — secrets template
- ✅ Built `core/database/db.py` — full database schema (11 tables)
- ✅ Built `core/security/auth.py` — JWT, bcrypt, rate limiting, encryption, kill switch
- ✅ Built `core/data/polymarket.py` — Polymarket data collector
- ✅ Built `core/agents/agent1_wallet_scanner.py` — Elite wallet scanner

### Next Session
- [ ] Agent 2: Timing engine
- [ ] Agent 3: Volume monitor
- [ ] Agent 4: Kelly sizer
- [ ] Claude AI analysis module
- [ ] Flask dashboard skeleton

---

## Roadmap

### Week 1 (Current)
- [x] Project structure
- [x] Security module
- [x] Database
- [x] Polymarket collector
- [x] Agent 1
- [ ] Agent 2
- [ ] Agent 3
- [ ] Agent 4

### Week 2
- [ ] Claude AI analysis layer
- [ ] Crypto data collector
- [ ] Stock/forex data collector
- [ ] Sports data collector
- [ ] Backtesting engine

### Week 3
- [ ] Flask personal dashboard
- [ ] Live signal display
- [ ] Telegram alerts
- [ ] Begin personal trading

### Week 4
- [ ] Public landing page
- [ ] User auth system
- [ ] Public signal feed (15-min delayed)
- [ ] Referral system
- [ ] Deploy to VPS

### Month 2+
- [ ] Copy trading infrastructure
- [ ] Payment integration (Stripe + crypto)
- [ ] API access tier
- [ ] Social media automation
- [ ] Scale to $5k–10k/month

---

## Bookmaker Integration (Added 2026-04-26)

### Overview
Four bookmaker feeds now integrated, covering 400+ bookmakers total:

| Feed | Bookmakers | Type | Update Speed |
|------|-----------|------|-------------|
| Betfair Exchange | 1 (exchange) | Official API — back + lay | Real-time stream |
| Smarkets Exchange | 1 (exchange) | Official API — back + lay | Real-time |
| OddsPapi | 350+ | Aggregator | Pre-match + live |
| Goalserve | 50+ | Aggregator | 30s pre-match, 1s live |

### Bookmakers Covered (via OddsPapi + Goalserve)
**Sharp (set true prices):** Pinnacle, SBOBet, Singbet, Betfair
**Soft (lag behind sharps = arb opportunity):**
Bet365, Bwin, Betano, 1xBet, Unibet, William Hill, Betway,
Betsson, Ladbrokes, Coral, Paddy Power, Marathon, 188Bet,
DraftKings, FanDuel, Caesars, MGM + 330 more

### Arbitrage Types Now Supported
1. **Live in-play arb** — Goalserve 1s feed, act within seconds
2. **Exchange arb** — Betfair vs Smarkets back/lay spread
3. **Cross-bookmaker sure bet** — OddsPapi 350+ books
4. **Sharp vs soft gap** — Pinnacle vs Bet365/Bwin/Betano
5. **Matched betting** — Back on soft book, lay on exchange

### Files Added
- `core/data/bookmakers/betfair.py` — Full Betfair Exchange trading
- `core/data/bookmakers/smarkets.py` — Smarkets Exchange trading
- `core/data/bookmakers/oddspapi.py` — 350+ bookmaker odds + arb
- `core/data/bookmakers/goalserve.py` — 50+ books, 1s live feed
- `core/data/bookmakers/bookmaker_master.py` — Master orchestrator

### New DB Tables
- `betfair_markets` — Cached Betfair market/runner data
- `bookmaker_odds` — Raw odds from OddsPapi + Goalserve
- `matched_bets` — Log of all matched betting positions

### API Keys Needed
| Service | Cost | Where to Get |
|---------|------|-------------|
| Betfair | Free (personal) | developer.betfair.com |
| Smarkets | Free | smarkets.com/developers |
| OddsPapi | Free 200 req/mo | oddspapi.io/register |
| Goalserve | Contact for trial | goalserve.com |

### Changelog
- 2026-04-26: Added Betfair, Smarkets, OddsPapi, Goalserve integrations
- 2026-04-26: Added bookmaker_master.py parallel orchestrator
- 2026-04-26: Added betfair_markets, bookmaker_odds, matched_bets DB tables

---

## DraftKings NBA Integration (Added 2026-04-26)

### IMPORTANT: DraftKings Trading Limitation
**DraftKings does NOT offer a public trading API.** You can READ their odds programmatically but you CANNOT place automated bets on DK via API.

### Strategy We Use
1. **Read DK odds** from 4 sources for redundancy
2. **Compare** DK lines vs Pinnacle (sharp book) for value detection
3. **Detect arbitrage** between DK and other US bookmakers
4. **Find player prop edges** (DK has weakest pricing on props)
5. **Execute trades on Betfair Exchange** using DK signals (Betfair has full trading API)

### Data Sources for DraftKings NBA
| Source | Cost | What It Gives |
|--------|------|--------------|
| DK Direct (unofficial) | FREE, no key | Full DK markets, no rate limit |
| The Odds API | FREE 500/mo | DK + 40 US books, official |
| BALLDONTLIE | FREE tier | NBA stats + live odds |
| OpticOdds | Paid | Deepest DK coverage, props |
| Unabated | Paid | DK + Pinnacle, WebSocket |
| SportsDataIO | Paid | Opening + closing lines |

### Opportunity Types Detected
- **DK value bets** — DK odds better than Pinnacle (3%+ edge)
- **DK cross-book arb** — Back DK on outcome A + competitor on outcome B
- **DK player prop value** — Props with 5%+ edge vs consensus

### Files Added
- `core/data/bookmakers/draftkings.py` — Multi-source DK NBA integration

### Updated Files
- `bookmaker_master.py` — Now includes `run_draftkings_nba_feed()` thread
- `config/.env.example` — Added BALLDONTLIE_API_KEY

### Changelog
- 2026-04-26: Added DraftKings NBA integration (read-only)
- 2026-04-26: Added BALLDONTLIE NBA stats source
- 2026-04-26: Added DK NBA feed to bookmaker_master parallel runner

---

## DraftKings Integration (Added 2026-04-26)

### Status: ⚠️ READ-ONLY (Legal Compliance)

**Critical fact:** DraftKings has NO official API for trading. Auto-bet placement
violates ToS = account closure + voided winnings + potential legal action.

### What We Built
- `core/data/bookmakers/draftkings.py`
- Pulls NBA, NFL, NHL, MLB odds + player props from public DK endpoints
- Used for SIGNAL GENERATION only

### Coverage
| Sport | Markets Available |
|-------|------------------|
| NBA | Moneyline, spread, totals, player props (points, rebounds, assists, 3PM) |
| NFL | Moneyline, spread, totals, player props |
| NHL | Moneyline, spread, totals |
| MLB | Moneyline, spread, totals, player props |
| College Football, Basketball | Available |
| MMA, Boxing, Tennis, Soccer, Golf, Esports | Available |

### Strategy: How We Profit From DK Data Legally

**Approach 1 — Manual Placement (you place bets)**
1. System detects DK offering value vs sharp books (Pinnacle)
2. Sends Telegram alert: "BACK Lakers @ +150 on DraftKings"
3. You place bet manually on DraftKings app/web
4. System tracks the bet in our database

**Approach 2 — Cross-Exchange Arbitrage (fully automated)**
1. System detects DK price > Betfair lay price
2. Bot places lay on Betfair automatically (legal)
3. Sends alert: "Place back on DK manually"
4. You place DK bet within 60 seconds
5. Both bets settle = guaranteed profit

**Approach 3 — Pure Signal Source (never bet on DK)**
1. Use DK odds purely as data
2. Execute all bets on Betfair/Smarkets exchanges
3. Zero DK ToS risk

### Files Added
- `core/data/bookmakers/draftkings.py`

### Changelog
- 2026-04-26: Added DraftKings sportsbook integration (read-only)
- 2026-04-26: Added DK ↔ Betfair arbitrage detector
- 2026-04-26: Added DK value bet detector vs sharp books

---

## 🎯 PIVOT: REALISTIC PROFIT MARGIN FOCUS (Stocks-First)

### Why We Pivoted
After researching actual bookmaker margins (DraftKings 7.1%, FanDuel 13.1%),
we shifted focus to where REALISTIC, PROVEN, REPEATABLE profits exist:
**stock market quant strategies with backtested returns.**

### Realistic Annual Return Targets

| Strategy | Annual Return | Sharpe | Max DD |
|----------|--------------|--------|--------|
| Buy & Hold S&P 500 | ~10% | 0.5 | -50% |
| Momentum (12-1) | 12-15% | 0.7 | -25% |
| Trending Value | 18-22% | 0.8 | -30% |
| Mean Reversion (RSI) | 9-13% | 0.6 | -15% |
| Quality (ROE+Low Debt) | 13-17% | 0.9 | -20% |
| Insider Trading Signal | 15-20% | 1.0 | -22% |
| ML Multi-factor | 20-30% | 1.0+ | -28% |
| **Combined (our system target)** | **25-40%** | **1.2+** | **-20%** |

### What This Means for $100 Starting Capital

| Period | Conservative (15%/yr) | Target (30%/yr) | Aggressive (45%/yr) |
|--------|----------------------|-----------------|---------------------|
| Year 1 | $115 | $130 | $145 |
| Year 2 | $132 | $169 | $210 |
| Year 3 | $152 | $220 | $305 |
| Year 5 | $201 | $371 | $640 |

**Reality check:** Personal trading scales slowly. Platform income (subscriptions,
copy trading fees, referrals) is what gets us to $5-10k/month — NOT the $100 capital.

### New Stock APIs Added

| API | Best For | Cost |
|-----|---------|------|
| Polygon.io | Real-time prices, <10ms latency | $29/mo |
| FMP | Fundamentals, 30 yrs history, screener | $19/mo |
| Finnhub | News sentiment, insider data, earnings | Free 60/min |
| Tiingo | Premium historical, factor models | $10/mo |
| Yahoo Finance | Free backup, deep history | FREE |

### Six Quant Strategies Built

1. **Momentum (12-1)** — Buy stocks that outperformed last 12 months
2. **Trending Value** — Combines value metrics + 6-month momentum (best backtest)
3. **Mean Reversion** — Buy oversold (RSI<30), sell overbought
4. **Insider Trading** — Track CEO/CFO buying their own stock (highest Sharpe)
5. **News Sentiment** — Short-term moves driven by sentiment
6. **Analyst Upgrades** — Wall Street rating changes

### Master Strategy: Multi-Signal Consensus
Each stock gets scored across all 6 strategies. When 4+ strategies agree
on BUY, that's a HIGH confidence pick (target 30-40% annual return).

### Files Added
- `core/data/stocks/stock_apis.py` — All 5 stock data APIs
- `core/strategies/stock_strategies.py` — 6 backtested strategies + master combiner

### New DB Tables
- `stock_signals` — All generated signals with confidence tiers
- `backtest_results` — Historical performance of each strategy

### Changelog
- 2026-04-26: Pivoted to stocks-first realistic profit focus
- 2026-04-26: Added Polygon.io, FMP, Finnhub, Tiingo, yfinance integrations
- 2026-04-26: Built 6 quant strategies with research-backed expected returns
- 2026-04-26: Built multi-strategy consensus engine

---

## Stocks Trading System (Added 2026-04-26)

### Realistic Profit Targets (Honest Numbers)
| Sharpe Ratio | Quality | Realistic Annual Return |
|-------------|---------|------------------------|
| < 0.5 | Don't trade | Negative or random |
| 0.5–1.0 | Mediocre | 5-15% |
| 1.0–1.5 | Good | 15-30% |
| 1.5–2.0 | Great | 30-50% |
| 2.0–3.0 | Excellent | 50-80% |
| 3.0+ | Elite (rare) | 80%+ |

**Our target:** Sharpe 1.5-2.0, Max Drawdown < 10%, CAGR 30-50%

### Architecture
```
data_layer.py        → Price data + REAL cost model (commission/spread/slippage)
strategies/          → 5 strategies across 3 risk profiles + 3 timeframes
risk/risk_manager.py → Kelly, drawdown circuit breaker, approval gate
backtesting/engine.py → Walk-forward backtests, no curve-fitting
brokers/brokers.py   → Alpaca (US), IBKR (global), Trade Republic (DE)
stocks_master.py     → End-to-end orchestrator
```

### 5 Strategies Built
1. **MeanReversionConservative** — Swing, conservative (RSI<30 + lower BB)
2. **MomentumMACD** — Swing, moderate (MACD cross + above 50 SMA)
3. **BreakoutModerate** — Swing, moderate (20-day high + volume)
4. **GapAndGo** — Day trading, aggressive (gaps + volume)
5. **TrendFollowingLong** — Position, moderate (Donchian + 200 SMA)

### Watchlist
- **US Mega Cap** (15 stocks)
- **US Growth** (13 stocks)
- **European DAX/FTSE** (15 stocks)
- **ETFs** (18 funds)
- **Indices** (8 benchmarks)
- **Leveraged ETFs** (8 — high risk/reward)
- **Total: ~70+ symbols**

### Real Cost Model (German trader trading US/EU stocks)
| Asset Type | Round-Trip Cost |
|-----------|----------------|
| US Mega Cap (AAPL, MSFT) | ~0.12% |
| US ETFs (SPY, QQQ) | ~0.10% |
| US Growth (PLTR) | ~0.45% |
| European Stocks (SAP.DE) | ~1.16% |

**Strategy MUST beat these costs to be profitable.**

### Risk Management
- Max 1% capital risked per trade
- Max 5 open positions
- Max 10% portfolio drawdown → KILL SWITCH activates
- Max 3% daily loss → trading paused for day
- Max 20% in any single position
- Fractional Kelly (0.25x) for position sizing
- Minimum 1.5:1 risk/reward required

### Files Added
- `core/stocks/data_layer.py`
- `core/stocks/strategies/strategies.py`
- `core/stocks/risk/risk_manager.py`
- `core/stocks/backtesting/engine.py`
- `core/stocks/brokers/brokers.py`
- `core/stocks/stocks_master.py`

### Changelog
- 2026-04-26: Added complete stocks trading system
- 2026-04-26: Added 5 strategies across 3 risk profiles
- 2026-04-26: Added realistic backtesting with cost modeling
- 2026-04-26: Added Alpaca + IBKR broker integrations
- 2026-04-26: Added Kelly + drawdown risk management

---

## Phase 2 Complete (2026-05-05)

### What Was Built This Session

**Polymarket Agents 2, 3, 4**
- `core/agents/agent2_timing_engine.py` — Reverse-engineers wallet timing patterns (peak hours, days, lead times before resolution)
- `core/agents/agent3_volume_monitor.py` — Real-time volume spike detector, cross-references with elite wallets from Agent 1
- `core/agents/agent4_kelly_sizer.py` — Master coordinator: composes signals from all agents, sizes positions with fractional Kelly (0.25x) + hard 1.4% drawdown cap per position

**Claude AI Analysis Brain**
- `claude/analyzer.py` — Signal synthesizer that analyzes signals, detects cross-market patterns, optimizes portfolio allocation, assesses risk, generates daily summaries

**Flask Web Dashboard**
- `dashboard/app.py` — REST API endpoints for all data
- `dashboard/templates/dashboard.html` — Dark-themed real-time UI, auto-refreshes every 10s

**Telegram Alert System**
- `alerts/telegram_alerts.py` — Instant notifications for signals, arbitrage, spikes, trades, drawdowns, kill switch, daily summaries
- Duplicate suppression (5-min window)

**Unified main.py**
- Single command: `python main.py` runs everything
- Scheduled: Polymarket agents (6h), stocks (1h), bookmakers (30min), Claude summary (daily 6pm)
- Dashboard in background thread, alerts on signals

### Complete System Status
✅ Foundation, Data (25+ APIs), Agents 1-4, Stocks system, Arb engine, Claude AI, Dashboard, Telegram, Validation pipeline

### Changelog
- 2026-05-05: Built Agents 2, 3, 4 + Claude AI brain + Flask dashboard + Telegram alerts
- 2026-05-05: Unified main.py orchestrator

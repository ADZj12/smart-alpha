# 🧠 Smart Alpha — AI Quantitative Trading Platform

> Multi-asset, multi-strategy trading & signal platform built with Claude AI
> Trades stocks, crypto, prediction markets, and sports — all in one system

---

## 📋 What's Inside

```
smart-alpha/
├── config/              # Configuration & secrets
│   ├── .env.example     # Template — copy to .env and fill in
│   └── settings.py      # Central config loader
│
├── core/
│   ├── agents/          # Smart wallet scanning agents (1-4)
│   ├── arbitrage/       # Cross-market arb detector
│   ├── data/            # 25+ API integrations
│   │   ├── aggregators/      # CMC, Bitquery, Oddpool, etc.
│   │   ├── bookmakers/       # Betfair, DraftKings, OddsPapi, Goalserve
│   │   ├── crypto/           # Binance, Bybit, OKX, Kraken
│   │   ├── prediction_markets/ # Kalshi, Limitless, Manifold
│   │   ├── sports/           # Odds API, Football API, SportsTensor
│   │   ├── traditional/      # Alpha Vantage, Twelve Data, Yahoo
│   │   └── polymarket.py
│   ├── database/        # SQLite schema (14 tables)
│   ├── security/        # JWT, encryption, kill switch, rate limiter
│   └── stocks/          # Full stocks trading system
│       ├── strategies/       # 5 trading strategies
│       ├── backtesting/      # Walk-forward backtest engine
│       ├── brokers/          # Alpaca, IBKR, Trade Republic
│       ├── risk/             # Kelly + drawdown protection
│       ├── data_layer.py     # Real cost model
│       └── stocks_master.py  # Orchestrator
│
├── docs/
│   └── DOCUMENTATION.md  # Complete project docs
│
├── main.py              # Single entry point — runs everything
├── requirements.txt     # Python dependencies
└── README.md            # This file
```

---

## 🚀 Quick Start

### 1. Prerequisites
- **Python 3.11+** ([download](https://www.python.org/downloads/))
- **Windows 10/11, macOS, or Linux**
- **Internet connection**

### 2. Installation

```bash
# Clone or extract project
cd smart-alpha

# Create virtual environment
python -m venv venv

# Activate venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Configuration

```bash
# Copy environment template
cp config/.env.example config/.env

# Edit config/.env with your API keys
# (Notepad on Windows, nano/vim on Linux/Mac)
```

**Minimum keys to start:**
- `ANTHROPIC_API_KEY` — Get free at [console.anthropic.com](https://console.anthropic.com)
- Generate random strings for:
  - `JWT_SECRET`
  - `FLASK_SECRET_KEY`
  - `DB_ENCRYPTION_KEY`

**Recommended free API keys:**
- **Alpaca** (US stocks, free) — [alpaca.markets](https://alpaca.markets)
- **Twelve Data** (stocks/forex, free 800 req/day) — [twelvedata.com](https://twelvedata.com)
- **CoinMarketCap** (crypto, free 10k req/month) — [coinmarketcap.com/api](https://coinmarketcap.com/api)
- **The Odds API** (sports, free 500 req/month) — [the-odds-api.com](https://the-odds-api.com)

### 4. Initialize Database

```bash
python core/database/db.py
```

Should print: `✅ Database initialized with all tables.`

### 5. Test Components

```bash
# Test config
python config/settings.py

# Test security module
python core/security/auth.py

# Test Polymarket connection
python core/data/polymarket.py

# Test stocks system
python core/stocks/stocks_master.py
```

### 6. Run Full System

```bash
python main.py
```

---

## 🏗️ Architecture

```
                    ┌─────────────────────────┐
                    │      MAIN.PY            │
                    │  (Single Entry Point)   │
                    └──────────┬──────────────┘
                               │
        ┌──────────────────────┼──────────────────────┐
        │                      │                      │
   ┌────▼─────┐         ┌──────▼──────┐       ┌──────▼──────┐
   │  DATA    │         │   AGENTS    │       │   RISK      │
   │  LAYER   │────────▶│             │──────▶│   MANAGER   │
   │ (25 APIs)│         │ Agent 1: 🔍 │       │             │
   └──────────┘         │ Agent 2-4 🔨│       │ Kelly       │
                        └──────┬──────┘       │ Drawdown    │
                               │              │ Approval    │
                        ┌──────▼──────┐       └──────┬──────┘
                        │  CLAUDE AI  │              │
                        │ (Coming)    │              │
                        └──────┬──────┘              │
                               │                      │
                  ┌────────────┼────────────────┬────▼──────┐
                  │            │                │           │
            ┌─────▼────┐  ┌────▼─────┐    ┌────▼─────┐ ┌──▼───┐
            │ STORAGE  │  │EXECUTION │    │DASHBOARD │ │ALERTS│
            │ SQLite   │  │ Brokers  │    │(Coming)  │ │TG/Em │
            └──────────┘  └──────────┘    └──────────┘ └──────┘
```

---

## 💼 What's Built (Phase 1 Complete)

### ✅ Foundation
- [x] Project structure
- [x] Config & secrets management
- [x] Logging system
- [x] Database (14 tables)
- [x] Security (JWT, encryption, kill switch, rate limiter)

### ✅ Data Sources (25+ APIs)

**Prediction Markets**
- [x] Polymarket (free)
- [x] Kalshi
- [x] Limitless
- [x] Opinion
- [x] Manifold

**Crypto Exchanges**
- [x] Binance (free price data)
- [x] Bybit (free)
- [x] OKX (free)
- [x] Kraken (free)
- [x] CoinGecko (free)

**Bookmakers**
- [x] Betfair Exchange (official API, full trading)
- [x] Smarkets Exchange (2% commission)
- [x] OddsPapi (350+ books incl. Bet365, Bwin, Betano)
- [x] Goalserve (50+ books, 1s live odds)
- [x] DraftKings (read-only, US compliance)

**Sports**
- [x] The Odds API
- [x] API-Football
- [x] SportsTensor

**Traditional Markets**
- [x] Alpha Vantage
- [x] Twelve Data
- [x] Yahoo Finance

**Aggregators**
- [x] CoinMarketCap
- [x] Bitquery (on-chain GraphQL)
- [x] Oddpool
- [x] FinFeed
- [x] Dome

### ✅ Trading Logic
- [x] Stocks system (5 strategies × 3 risk profiles × 3 timeframes)
- [x] Cross-exchange arbitrage detector
- [x] Sports arbitrage detector
- [x] Funding rate arbitrage
- [x] Polymarket Agent 1 (wallet scanner)

### ✅ Risk Management
- [x] Kelly Criterion position sizer
- [x] Drawdown circuit breaker
- [x] Daily loss limits
- [x] Trade approval gate
- [x] Real cost model (commission/spread/slippage)

### ✅ Backtesting
- [x] Walk-forward engine
- [x] Sharpe & Sortino ratios
- [x] Max drawdown tracking
- [x] Profit factor analysis
- [x] Per-strategy & portfolio backtesting

### ✅ Broker Integrations
- [x] Alpaca (US stocks, free)
- [x] Interactive Brokers (global)

---

## 🔨 Coming Next (Phase 2-3)

- [ ] Polymarket Agents 2, 3, 4 (timing, volume, Kelly)
- [ ] Claude AI analysis layer (signal synthesis)
- [ ] Flask web dashboard
- [ ] Telegram alert system
- [ ] Crypto trading execution
- [ ] Public-facing platform
- [ ] Copy trading infrastructure
- [ ] Payment processing (Stripe)

---

## 📊 Realistic Performance Targets

| Metric | Target |
|--------|--------|
| Sharpe Ratio | 1.5–2.0 |
| Annual Return | 30–50% |
| Max Drawdown | < 10% |
| Win Rate | 55–65% |
| Profit Factor | 1.5–2.5 |

**Note:** Don't expect 70%+ per trade — that's a fantasy. Real edges compound over many trades.

---

## 🔒 Security & Safety

- All secrets in `.env` (never committed to git)
- Database encryption for sensitive data
- Bcrypt password hashing
- JWT tokens with expiry
- Rate limiting per IP
- Audit log for all actions
- Kill switch — one command stops everything
- Hard drawdown limits (10% portfolio, 3% daily)

---

## 📜 License & Disclaimer

**Personal Use Only.**

Trading involves substantial risk of loss. Past performance does not guarantee future results. This software is provided "as is" without warranty. The developer is not responsible for any financial losses.

**Always:**
- Start with paper trading
- Never risk more than you can afford to lose
- Test strategies extensively before going live
- Comply with local laws and regulations

---

## 📞 Documentation

See `docs/DOCUMENTATION.md` for full technical documentation, including:
- Database schema
- API integration details
- Strategy logic
- Risk management rules
- Deployment guide
- Monetization strategy

---

**Built with Claude AI by Anthropic** 🤖

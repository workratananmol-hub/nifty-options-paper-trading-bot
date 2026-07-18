# NIFTY Paper Options Research Bot

> **PAPER ONLY** — this project **never places, modifies, or cancels real broker orders**.
> Simulated research desk for NIFTY 50 long-options strategies. Not financial advice. Not a live trading system.

[Project page](https://workratananmol-hub.github.io/nifty-options-paper-trading-bot/) · [Setup](docs/SETUP.md) · [Architecture](docs/ARCHITECTURE.md) · [Security](SECURITY.md)

![Architecture overview](images/nifty-paper-bot-architecture.png)

| | |
| --- | --- |
| **Mode** | `TRADING_MODE=paper` only (hard gate at startup) |
| **Default capital** | **INR 100,000** simulated |
| **Risk per trade** | **1%** of current equity (stop-based sizing) |
| **Max premium** | **8%** of current equity |
| **Orders** | None — paper fills + local journal only |
| **Broker data** | Optional Dhan **market-data** (read-only adapter) |

Zero paper trades is a valid, safe outcome when risk, cash, fees, spread, liquidity, or depth gates reject size.

---

## What this is

A **paper-only** research stack for NIFTY 50 options:

- Offline **fixture** path (no credentials)
- Optional **Dhan read-only** market data for live quotes/chains/candles
- Strategy lab + liquidity-aware contract selector
- Simulated fills with approximate Indian option costs
- SQLite journal, Excel/CSV P&L ledgers
- Evidence-safe walk-forward backtest (refuses to crown a winner without adequate data)
- Optional **n8n** webhook → Google Sheets (inactive template; no broker nodes)
- Local FastAPI dashboard/API (paper status, not an order router)

**Out of scope:** live order placement, naked short options, overnight inventory, guaranteed edge, AI “certainty.”

---

## Quickstart

### Requirements

- Python **3.12+** (developed/tested on **3.14**)
- Windows, macOS, or Linux with `Asia/Kolkata` timezone data

### Windows (PowerShell)

```powershell
git clone https://github.com/workratananmol-hub/nifty-options-paper-trading-bot.git
cd nifty-options-paper-trading-bot
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Keep TRADING_MODE=paper. Leave DHAN_* empty for offline fixtures.
python -m src.cli fixture-demo
python -m pytest -q
```

### Unix / macOS

```bash
git clone https://github.com/workratananmol-hub/nifty-options-paper-trading-bot.git
cd nifty-options-paper-trading-bot
python -m pip install -r requirements.txt
cp .env.example .env
# Keep TRADING_MODE=paper. Leave DHAN_* empty for offline fixtures.
python -m src.cli fixture-demo
python -m pytest -q
```

`.env.example` is a **human template only**. Runtime loads process env + local `.env` + code defaults — **never** the template file.

### Continuous paper engine (fixtures)

```text
python -m src.cli run-engine --fixtures
```

### Local API / dashboard

```text
python -m uvicorn src.api:app --port 8000
```

Open `http://127.0.0.1:8000` — banner shows **PAPER ONLY**. No order endpoints exist.

---

## Simulated capital & risk defaults

| Control | Default | Env |
| --- | --- | --- |
| Starting paper capital | **₹1,00,000** | `STARTING_CAPITAL` |
| Risk per trade | **1.0%** of current equity | `RISK_PER_TRADE_PCT` |
| Max premium allocation | **8%** of current equity | `MAX_PREMIUM_ALLOCATION_PCT` |
| Max daily loss | 1.5% of **starting capital** baseline | `MAX_DAILY_LOSS_PCT` |
| Max entries / day | 2 | `MAX_ENTRIES_PER_DAY` |
| Max open positions | 1 | `MAX_OPEN_POSITIONS` |
| Stop / target | 25% / 35% of premium | `STOP_LOSS_PCT`, `TARGET_PCT` |
| Max spread | 2% | `MAX_SPREAD_PCT` |
| Min OI / volume | 5000 / 500 | `MIN_OPTION_OI`, `MIN_OPTION_VOLUME` |
| Min days to expiry | 1 (excludes 0-DTE by default) | `MIN_DAYS_TO_EXPIRY` |

Full table: [docs/RISK.md](docs/RISK.md).

---

## Dhan read-only market data (optional)

Dhan is used for **market data only**. The adapter is `DhanReadOnlyAdapter` — **no** `place_order` / `modify_order` / `cancel_order` (or related) methods.

1. Copy `.env.example` → `.env`.
2. Set placeholders only in your private `.env` (never commit real values):

```env
TRADING_MODE=paper
USE_FIXTURES=false
DHAN_CLIENT_ID=your_client_id_here
DHAN_ACCESS_TOKEN=your_access_token_here
```

3. Ensure an active **Dhan Data API** subscription. Authentication alone is not data entitlement. Missing quotes fail closed (no fabricated LTP/OI).
4. Run paper engine (still **paper fills only**):

```text
python -m src.cli run-engine
```

Details: [docs/CONNECTORS.md](docs/CONNECTORS.md), [docs/SETUP.md](docs/SETUP.md).

Official references: [Dhan authentication](https://dhanhq.co/docs/v2/authentication/), [market quote](https://dhanhq.co/docs/v2/market-quote/), [option chain](https://dhanhq.co/docs/v2/option-chain/), and [instrument master](https://dhanhq.co/docs/v2/instruments/).

---

## Backtest schema (exact)

Research CSVs must include executable option quotes. Spot close is **never** used as option premium. Spreads are **never** fabricated.

**Required columns:**

```text
timestamp, open, high, low, close, volume,
ce_bid, ce_ask, pe_bid, pe_ask,
ce_security_id, pe_security_id,
ce_expiry, pe_expiry, ce_strike, pe_strike,
ce_quote_timestamp, pe_quote_timestamp,
quantity   # or lot_size
```

**Rules (summary):**

- Timestamps strictly increasing weekday NSE regular-session minutes
- CE and PE use **distinct** quote series
- Next-bar fills (signal at bar `i`, enter at `i+1` ask; exit at bid + costs)
- Unaffordable entries skipped — never forced
- Synthetic API smoke **never** declares a winner
- Winner only after chronological dev / OOS / holdout evidence

```text
python -m src.cli backtest --csv data/your_options_bars.csv
```

See [docs/STRATEGY.md](docs/STRATEGY.md) and [docs/DATA_COLLECTION.md](docs/DATA_COLLECTION.md).

---

## P&L and journal outputs

| Path | Contents |
| --- | --- |
| `output/logs/paper_journal.sqlite3` | Paper journal (trades, risk, decisions) |
| `output/logs/pnl-ledger.xlsx` | Sheets: **Trades**, **Daily PnL**, **Summary** |
| `output/logs/trades.csv` | Flat trade log |
| `output/logs/fixture/` | Isolated fixture-demo storage only |
| `output/backtests/` | Optional backtest artifacts |
| `output/cache/` | Constituent / master caches |

**Excel / CSV trade columns:**
`trade_id`, `symbol`, `option_type`, `strike`, `expiry`, `direction`, `lots`, `quantity`, `entry_price`, `exit_price`, `entry_fees`, `exit_fees`, `slippage_cost`, `pnl`, `pnl_pct`, `entry_time`, `exit_time`, `exit_reason`, `strategy`, `mode`

**Summary metrics (Excel):** mode=`PAPER ONLY`, starting capital, trades, net P&L, win rate, profit factor, expectancy, max drawdown, ending equity.

```text
python -m src.cli export-ledger
```

**Fixture P&L is not live performance evidence.** Paper results do not imply profitability.

---

## n8n Google Sheets connector (optional)

1. Import [`automation/pnl-to-google-sheets-webhook.json`](automation/pnl-to-google-sheets-webhook.json) into n8n.
2. Workflow ships **`active: false`** with `REPLACE_*` placeholders only.
3. Configure Google Sheets credential + spreadsheet id in **your** n8n instance.
4. Activate workflow; set `N8N_PNL_WEBHOOK_URL` to the webhook URL.
5. Nodes: webhook → transform → Google Sheets append → respond. **No broker/order nodes.**

Payload event: `paper_trade_closed` with `mode: "paper"`. See [docs/CONNECTORS.md](docs/CONNECTORS.md).

---

## Project layout

| Path | Purpose |
| --- | --- |
| `src/strategies/` | Strategy lab + contract selector |
| `src/data/` | Dhan RO adapter, fixtures, market context |
| `src/engine/` | Paper engine, risk, fills, journal, Excel, webhook |
| `src/backtest/` | Walk-forward evaluator |
| `docs/` | User docs + GitHub Pages (`index.html`) |
| `docs/audit/` | Internal review history (not product marketing) |
| `automation/` | Inactive n8n template |
| `output/` | Runtime logs/cache/backtests (**gitignored**) |
| `images/` | Architecture diagram asset |
| `scripts/` | Release safety checks |

---

## Documentation

| Doc | Description |
| --- | --- |
| [docs/index.html](docs/index.html) | GitHub Pages project page |
| [docs/SETUP.md](docs/SETUP.md) | Install, env, commands, API |
| [docs/RISK.md](docs/RISK.md) | Risk defaults, session, fills |
| [docs/STRATEGY.md](docs/STRATEGY.md) | Strategy lab + backtest rules |
| [docs/RESEARCH.md](docs/RESEARCH.md) | Research notes & data limits |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System architecture |
| [docs/CONNECTORS.md](docs/CONNECTORS.md) | Dhan RO, n8n, API surface |
| [docs/DATA_COLLECTION.md](docs/DATA_COLLECTION.md) | Fixtures, live data, CSV schema |
| [docs/PUBLIC_DEPLOYMENT.md](docs/PUBLIC_DEPLOYMENT.md) | Public repo & Pages hygiene |
| [SECURITY.md](SECURITY.md) | Security policy |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution rules |

---

## Security (public release)

- **Never** commit `.env`, tokens, client secrets, or real account IDs.
- Credentials: placeholders in `.env.example` only; real values stay local.
- Do not publish `output/` journals, Excel ledgers, or private caches.
- `TRADING_MODE` must remain `paper`; non-paper values raise at startup.
- Safety gate: `python scripts/check_public_release_safety.py`
- Full policy: [SECURITY.md](SECURITY.md)

---

## Roadmap (research only)

Planned or open research items — **not** commitments, and **not** live-trading features:

1. Richer historical option-quote datasets under the same fail-closed schema
2. Additional defined-risk long-premium strategy candidates with walk-forward gates
3. Better holiday/calendar maintenance as NSE publishes years
4. Dashboard UX polish for paper status / decision logs
5. Optional debit-spread research (still no naked short, no live orders)

Explicitly **not** on the roadmap for this repository: broker order routers, live auto-execution, or “guaranteed profit” claims.

---

## Commands cheat sheet

```text
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/check_public_release_safety.py
python -m src.cli fixture-demo
python -m src.cli analyze-once --fixtures --force
python -m src.cli run-engine --fixtures
python -m src.cli export-ledger
python -m src.cli backtest --csv data/sample.csv
python -m src.cli context --fixtures
python -m uvicorn src.api:app --port 8000
```

---

## Disclaimer

This software is for **education and research**. Paper and backtest results are **not** forecasts. Markets involve loss of capital. Nothing here is investment, tax, or trading advice. The authors accept no liability for decisions made from this tooling.

## License

[MIT](LICENSE)

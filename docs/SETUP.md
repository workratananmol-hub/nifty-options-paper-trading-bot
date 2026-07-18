# Setup — NIFTY Paper Options Research System

## Safety first

- **TRADING_MODE must be `paper`.** Any other value raises at startup.
- This codebase **never places, modifies, or cancels real broker orders**.
- Dhan integration is **market-data only** (security master, quotes, chain, candles, OI/IV/Greeks when available).
- `DhanReadOnlyAdapter` exposes **no** execution methods (not even stubs).
- No credentials belong in git. Use `.env` (gitignored). Never print access tokens.
- **Default simulated capital is ₹1,00,000.** Zero trades remains an acceptable, safe outcome when risk/cash/fees disallow size.

## Requirements

- Python 3.14+ (developed/tested on 3.14)
- Windows or any OS with zoneinfo `Asia/Kolkata`

```powershell
git clone https://github.com/workratananmol-hub/nifty-options-paper-trading-bot.git
cd nifty-options-paper-trading-bot
python -m pip install -r requirements.txt
# .env.example is a human template only — the app never loads it at runtime.
Copy-Item .env.example .env
```

Edit `.env` placeholders only (`TRADING_MODE=paper` required). Leave Dhan empty to run fully offline on fixtures.

### Dhan token & data entitlement

Dhan credentials authenticate the account, but live quotes, option chains and historical market data also require an **active Dhan Data API subscription**. Authentication alone is not data entitlement. If market data fails, the system fails closed (no fabricated LTP/OI).

### Market-hours behavior

- Session timezone: **Asia/Kolkata**, regular cash/index session ~09:15–15:30.
- Outside market hours with **no open paper position**: engine makes **zero** source market-data calls.
- Outside market hours with an **open** paper position: only mark/force-close quotes are fetched.
- Intraday candles are sessionized to the **current IST trading day** (OR/VWAP reset daily). Still-forming and future minute bars are excluded.

Canonical env template: [`.env.example`](../.env.example). Runtime loads only process environment variables and the local `.env`, then code defaults — never the template.

Strict liquidity defaults (configurable): risk/trade **1%**, max premium **8%** of **current equity**, max spread **2%**, min OI **5000**, min volume **500**, stop **25%**, target **35%**, max daily loss **1.5% of starting capital baseline**, max **2** entries, max **1** open, **min days-to-expiry = 1** (excludes 0-DTE by default via `MIN_DAYS_TO_EXPIRY`).

### Backtest data schema

Research backtests require timestamped intraday rows with spot OHLCV, **distinct** `ce_bid/ce_ask/pe_bid/pe_ask`, CE/PE security IDs, expiries, strikes, quote timestamps, and `quantity` or `lot_size`. `/api/backtest` without a CSV runs **synthetic smoke only** (no winner). See `docs/STRATEGY.md`.

## Credentials (optional)

| Variable | Purpose |
| --- | --- |
| `DHAN_CLIENT_ID` | Dhan client id for **read-only** market data |
| `DHAN_ACCESS_TOKEN` | Dhan access token (never commit / never log) |
| `N8N_PNL_WEBHOOK_URL` | Optional webhook for closed paper trades |
| `USE_GLOBAL_CONTEXT` | When `true`, fetch yfinance global proxies (live only; ≥5 min cache) |
| `EVENT_RISK` / `EVENT_RISK_NOTE` | Manual event-risk veto flag |
| `ADMIN_API_KEY` | Optional; when set, mutating API endpoints require `X-Admin-Key` |
| `ENABLE_TEST_ENDPOINTS` | Must be `true` to expose `/api/fixture-cycle` |
| `RUN_ENGINE_IN_API` | When `true`, FastAPI starts **exactly one** background paper loop |

With credentials and `USE_FIXTURES=false`, the app uses `DhanReadOnlyAdapter`. Without credentials, fixtures are used automatically.

## Single unattended paper-only launch paths

**Recommended (CLI — one process, one loop):**

```powershell
# Offline fixtures
python -m src.cli run-engine --fixtures

# Live market data (still paper fills only; needs Dhan data entitlement)
# Set USE_FIXTURES=false, DHAN_CLIENT_ID, DHAN_ACCESS_TOKEN in .env
python -m src.cli run-engine
```

**API + optional embedded loop (exactly one background engine):**

```powershell
# Dashboard/API only (no auto loop)
python -m uvicorn src.api:app --port 8000

# Unattended: API process also runs one paper loop
# Set RUN_ENGINE_IN_API=true in .env first — do not also run CLI engine against same journal
python -m uvicorn src.api:app --port 8000
```

Do **not** run CLI `run-engine` and `RUN_ENGINE_IN_API=true` against the same SQLite journal concurrently.

### Required user inputs for live paper

1. `TRADING_MODE=paper`
2. `USE_FIXTURES=false`
3. Valid `DHAN_CLIENT_ID` + `DHAN_ACCESS_TOKEN` with market-data entitlement
4. `STARTING_CAPITAL` (default 100000, simulated INR) sized so premium+fees can fit if you expect any trades
5. Optional: `EVENT_RISK`, strategy name, risk knobs

## Commands

```powershell
# Offline deterministic paper trade + ledger (isolated under output/logs/fixture/)
python -m src.cli fixture-demo

# One analysis cycle (fixtures)
python -m src.cli analyze-once --fixtures --force

# Continuous paper engine (still paper-only)
python -m src.cli run-engine --fixtures

# Export Excel/CSV from SQLite journal
python -m src.cli export-ledger

# Backtest from CSV under project data/ (CLI accepts path; API restricts to data dirs)
python -m src.cli backtest --csv data\sample.csv

# API / dashboard
python -m uvicorn src.api:app --port 8000
```

## Outputs

| Path | Contents |
| --- | --- |
| `output/logs/paper_journal.sqlite3` | Live paper journal (trades, risk, decisions) |
| `output/logs/fixture/` | Isolated fixture demo journal/ledgers only |
| `output/logs/pnl-ledger.xlsx` | Trades, Daily PnL, Summary |
| `output/logs/trades.csv` | Trade CSV log |
| `output/cache/` | Constituent / master caches |
| `output/backtests/` | Backtest artifacts (optional) |

**Fixture PnL is not live performance evidence.**

## n8n Google Sheets (optional)

Full guide: [n8n-google-sheets.md](n8n-google-sheets.md).

1. Import `automation/pnl-to-google-sheets-webhook.json` into n8n.
2. Workflow is **`active: false`** by default — placeholders only.
3. Configure Google Sheets credential + spreadsheet id.
4. Activate workflow and set `N8N_PNL_WEBHOOK_URL` to the webhook URL.
5. Nodes are webhook → transform → Google Sheets append → respond. **No broker/order nodes.**

## API endpoints

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/health` | PAPER ONLY |
| GET | `/api/status` | Capital, risk, position, signal, **heartbeat/source/error** |
| GET | `/api/context` | Market context snapshot |
| GET | `/api/strategies` | Strategy explanations |
| GET | `/api/position` | Open paper position |
| GET | `/api/trades` | Closed paper trades (chronological store) |
| GET | `/api/pnl` | P&L summary |
| POST | `/api/kill-switch?active=true` | Localhost or `X-Admin-Key` |
| POST | `/api/fixture-cycle` | Requires `ENABLE_TEST_ENDPOINTS=true`; isolated storage |
| POST | `/api/backtest` | CSV only from `data/` / `output/backtests` / `BACKTEST_DATA_DIR` |

CORS defaults to localhost origins only.

## Rate limits / data hygiene (live)

- Index spots batched where possible; quote throttle ≤1 request/sec
- Option chain cache ≥3s; candles ≥60s; expiry list session/day; global context ≥5 min
- No previous-close substitution for LTP; no `previous_oi` for current OI
- Quotes stamped with timezone-aware retrieval timestamp

## Tests

```powershell
python -m pytest -q
python -m compileall -q src tests
python -m pip check
```

## Data coverage & limitations

See [RESEARCH.md](RESEARCH.md) and [STRATEGY.md](STRATEGY.md). Context includes NIFTY spot, BankNifty, optional India VIX, constituent advance breadth when batch quotes resolve, nearest NIFTY FUTIDX basis when available, option-chain PCR/OI walls/IV/skew, liquidity, optional global yfinance proxies, and event-risk veto input. Failures return `None` (fail closed). It does **not** claim every causal market variable is observable, and **never implies profitability**.

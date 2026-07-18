# Architecture — NIFTY Paper Options Research

**PAPER ONLY.** No component in this system places real broker orders.

## Goals

1. Research NIFTY 50 **long options** with defined risk.
2. Fail closed on missing liquidity, quotes, OI, or unsafe config.
3. Keep a durable audit trail (SQLite + Excel/CSV).
4. Support offline fixtures and optional live **market data**.
5. Refuse non-paper modes at configuration load.

## High-level diagram

```text
┌──────────────────────────────────────────────────────────────────┐
│                     CLI / FastAPI (paper surface)                │
│  fixture-demo · run-engine · backtest · /api/* · local dashboard │
└────────────────────────────┬─────────────────────────────────────┘
                             │
                             ▼
┌──────────────────────────────────────────────────────────────────┐
│                         PaperEngine                              │
│  session gate · strategy · selector · risk · fills · journal     │
└───────┬───────────────────┬───────────────────┬──────────────────┘
        │                   │                   │
        ▼                   ▼                   ▼
┌───────────────┐   ┌───────────────┐   ┌───────────────────────┐
│ Market data   │   │ Strategies    │   │ Persistence / notify  │
│ fixtures  OR  │   │ + contract    │   │ SQLite journal        │
│ Dhan RO only  │   │   selector    │   │ Excel + CSV ledgers   │
│ + context     │   │               │   │ optional n8n webhook  │
└───────────────┘   └───────────────┘   └───────────────────────┘
```

Architecture image: [`../images/nifty-paper-bot-architecture.png`](../images/nifty-paper-bot-architecture.png).

## Layers

### Configuration (`src/config.py`)

- Loads process environment and local `.env` only.
- **Never** loads `.env.example` / `env.example` as runtime config.
- Hard gate: `TRADING_MODE` must equal `paper` or startup raises `ConfigError`.
- Default simulated capital **INR 100,000**; risk **1%** / premium cap **8%**.
- Validates numeric risk knobs into safe ranges (fail closed).

### Market data (`src/data/`)

| Module | Role |
| --- | --- |
| `fixtures.py` | Offline deterministic market source |
| `dhan_adapter.py` | `DhanReadOnlyAdapter` — quotes, chain, candles, master; **no order methods** |
| `security_master.py` | Instrument resolution / lot sizes when available |
| `market_context.py` | Sessionized candles, indicators, chain metrics, optional global proxies |
| `candles.py` | IST sessionization; reject bad OHLC / ordering |
| `global_context.py` | Optional yfinance proxies (`USE_GLOBAL_CONTEXT`) |
| `constituents.py` | NIFTY 50 list + cache for breadth |

Factory `create_market_data_source(settings)` chooses fixtures vs Dhan based on credentials and `USE_FIXTURES`.

### Strategies (`src/strategies/`)

- Candidates: opening-range/VWAP breakout, VWAP mean reversion, OI/liquidity momentum, **regime adaptive** (default).
- Scores are **heuristic**, not probabilities or AI confidence.
- `ContractSelector` enforces spread, OI, volume, depth, delta preference, DTE.

### Paper engine (`src/engine/`)

| Module | Role |
| --- | --- |
| `paper_engine.py` | Cycle: context → signal → size → paper fill → journal |
| `risk.py` | Day loss, cooldown, kill switch, sizing vs cash/premium caps |
| `fills.py` | Buy ask / sell bid + slippage; reject stale/missing quotes |
| `journal.py` | SQLite trades, open position, risk state, decisions |
| `excel_export.py` | Trades / Daily PnL / Summary + CSV |
| `webhook.py` | Optional closed-trade POST to n8n URL |

Atomic entry and close paths keep journal + risk state consistent. Fixture demos write only under `output/logs/fixture/`.

### Backtest (`src/backtest/`)

- Evidence-safe options evaluator with full quote schema.
- Chronological development / OOS / holdout partitions.
- Synthetic smoke never declares a winner.
- Metrics include drawdown, profit factor, expectancy, bootstrap uncertainty fields — **research only**.

### API (`src/api.py`)

- Local research dashboard and JSON endpoints.
- Status, context, strategies, position, trades, P&L.
- Mutating endpoints (kill switch, fixture cycle, backtest) restricted to localhost or optional `X-Admin-Key`.
- **No** order, modify, cancel, or broker-execution routes.

### Automation

- `automation/pnl-to-google-sheets-webhook.json` — inactive n8n template for **closed paper trades** only.

## Data flow (one paper cycle)

1. Session check (`Asia/Kolkata`, holiday calendar when known).
2. Build market context (or after-hours mark-only if open position).
3. Strategy emits LONG_CE / LONG_PE / FLAT with heuristic score.
4. Contract selector filters liquidity; may reject all candidates.
5. Risk manager sizes lots; may return zero (acceptable).
6. Paper fill simulates buy at ask + costs.
7. Journal stores open position; later exit updates trade + P&L.
8. Optional webhook on close; Excel/CSV on export.

## Safety boundaries

| Boundary | Enforcement |
| --- | --- |
| Paper mode only | `load_settings()` + `PaperEngine` constructor |
| No order surface | `DhanReadOnlyAdapter` + safety tests + release script |
| Secrets | `.env` gitignored; examples placeholders only |
| Fail closed | Missing LTP/OI/depth/spread → no trade |
| No overnight | Time exit / flatten before close |
| Long options only | Strategy + risk design |

## Output destinations

- Runtime journals/ledgers → `output/logs/` (local, gitignored)
- Backtests → `output/backtests/`
- Caches → `output/cache/`
- Public docs → `docs/` (Pages publish set; never runtime dumps)

## Related docs

- [SETUP.md](SETUP.md) · [RISK.md](RISK.md) · [STRATEGY.md](STRATEGY.md) · [RESEARCH.md](RESEARCH.md)
- [CONNECTORS.md](CONNECTORS.md) · [DATA_COLLECTION.md](DATA_COLLECTION.md) · [PUBLIC_DEPLOYMENT.md](PUBLIC_DEPLOYMENT.md) · [n8n-google-sheets.md](n8n-google-sheets.md)

# Data collection — fixtures, live market data, backtest CSVs

**PAPER ONLY.** Collected data feeds research and simulated fills. It does not authorize live orders.

## Principles

1. Prefer **fail closed** over fabricated prices, OI, or spreads.
2. Keep runtime dumps out of git (`output/` is gitignored).
3. Distinguish **fixture demos**, **live paper journals**, and **research CSVs**.
4. Executable option premiums are required for evidence-bearing backtests.

---

## 1. Offline fixtures

### Location

- Code fixtures: `src/data/fixtures/` (session + symbol helpers)
- Isolated demo journals: `output/logs/fixture/`

### Purpose

- Deterministic demos (`python -m src.cli fixture-demo`)
- CI and local tests without credentials
- Strategy smoke without market-hours dependency

### Rules

- Fixture storage must not overwrite live paper journal paths.
- Fixture P&L is **not** performance evidence.
- Do not publish fixture run artifacts as “results.”

---

## 2. Live market-data collection (paper research)

When `USE_FIXTURES=false` and Dhan credentials + Data API entitlement are present:

| Stream | Use |
| --- | --- |
| NIFTY / BankNifty spot | Context, signals |
| Option chain (bid/ask, OI, volume, IV, greeks when present) | Selection + liquidity |
| Historical / intraday candles | OR, VWAP, ATR, ADX, EMA |
| Security master | Lot size, instrument ids |
| Optional futures basis | Nearest NIFTY FUTIDX when resolvable |
| Optional breadth | Constituent advance % when batch quotes resolve |
| Optional global proxies | yfinance when `USE_GLOBAL_CONTEXT=true` |

### Caches

- Written under `output/cache/` (local only)
- In-process TTLs: quotes throttle, chain ≥3s, candles ≥60s, global ≥5 min

### Event risk

Not scraped automatically. Operator sets:

```env
EVENT_RISK=true
EVENT_RISK_NOTE=RBI policy day
```

or fixture field. Used as a veto / soft gate, not a full economic calendar.

### Honesty limits

Never claimed as complete causal market state:

- Perfect India VIX at all times
- Full depth ladder beyond top of book
- Guaranteed lot size without master resolution
- Profitability or edge

See [RESEARCH.md](RESEARCH.md).

---

## 3. Session & calendar hygiene

- Timezone: **Asia/Kolkata**
- Regular cash/index session ≈ **09:15–15:30**
- Candles sessionized to the **current IST trading day** for OR/VWAP
- Still-forming and future minute bars excluded
- Duplicate / out-of-order raw minutes fail closed
- NSE F&O holiday calendar maintained for configured years; unknown years → fail closed for unattended entry when calendar status is unknown

---

## 4. Paper journal & P&L outputs

Produced by the paper engine / export path — **not** for GitHub Pages.

| Artifact | Path (default) |
| --- | --- |
| SQLite journal | `output/logs/paper_journal.sqlite3` |
| Excel ledger | `output/logs/pnl-ledger.xlsx` |
| CSV trades | `output/logs/trades.csv` |

### Excel sheets

1. **Trades** — one row per closed paper trade
2. **Daily PnL** — `date`, `trades`, `pnl`, `cumulative_pnl`
3. **Summary** — mode, capital, net P&L, win rate, profit factor, expectancy, max drawdown, ending equity

### Trade columns

```text
trade_id, symbol, option_type, strike, expiry, direction, lots, quantity,
entry_price, exit_price, entry_fees, exit_fees, slippage_cost, pnl, pnl_pct,
entry_time, exit_time, exit_reason, strategy, mode
```

Export:

```text
python -m src.cli export-ledger
```

---

## 5. Backtest CSV schema (exact)

Research evaluator (`src/backtest/engine.py`) requires:

### Required columns

| Column group | Columns |
| --- | --- |
| Bar time | `timestamp` |
| Spot OHLCV | `open`, `high`, `low`, `close`, `volume` |
| CE quotes | `ce_bid`, `ce_ask` |
| PE quotes | `pe_bid`, `pe_ask` |
| Contract identity | `ce_security_id`, `pe_security_id`, `ce_expiry`, `pe_expiry`, `ce_strike`, `pe_strike` |
| Quote times | `ce_quote_timestamp`, `pe_quote_timestamp` |
| Size | `quantity` **or** `lot_size` (or `qty`) |

### Validation rules (summary)

- Spot close is **never** substituted for option premium
- Spreads are **never** fabricated
- Quotes must be positive, finite, non-crossed; stale quotes rejected
- OHLC internal consistency required
- Timestamps **strictly increasing** weekday regular-session minutes (no silent sort)
- Contract identity stable within a session; next-session rolls allowed
- Capital fidelity: sequential cash; skip unaffordable entries

### CLI

```text
python -m src.cli backtest --csv data/your_file.csv --capital 100000
```

### API

- `POST /api/backtest` without CSV → labelled **synthetic smoke**, `winner: null`
- With `csv_path` → must resolve under `data/`, `output/backtests/`, or `BACKTEST_DATA_DIR` only

### Sample layout

Store research CSVs under project `data/` (create as needed). Do not commit large proprietary dumps or credentials. Prefer anonymized or redistributable samples only.

---

## 6. What to collect for better research (roadmap-aligned)

Useful future datasets (still paper/research only):

1. Multi-session minute bars with full CE/PE quote schema above
2. Explicit quote timestamps and security ids per bar
3. Lot size and tick size columns when not constant
4. Annotated event-risk flags for holdout evaluation

Not required for v1 and **not** collected by default: personal broker order history (this repo has no order path).

---

## Related docs

- [STRATEGY.md](STRATEGY.md) — evaluator selection rules
- [CONNECTORS.md](CONNECTORS.md) — Dhan RO + n8n
- [SETUP.md](SETUP.md) — install and commands
- [PUBLIC_DEPLOYMENT.md](PUBLIC_DEPLOYMENT.md) — do not publish runtime data

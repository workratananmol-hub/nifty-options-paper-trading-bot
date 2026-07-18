# Connectors — market data, API, n8n

**PAPER ONLY.** Connectors do not submit broker orders. Dhan integration is **read-only market data**.

## 1. Dhan read-only market data

### Role

`src/data/dhan_adapter.py` → `DhanReadOnlyAdapter`

| Allowed | Forbidden |
| --- | --- |
| Security master | `place_order` |
| Index / option quotes | `modify_order` |
| Option chain + expiry list | `cancel_order` |
| Historical candles | slice / super / forever orders |
| OI / IV / Greeks when vendor supplies them | `convert_position` / any execution |

Safety tests and `scripts/check_public_release_safety.py` fail closed if execution surfaces appear.

### Configuration (placeholders)

Copy `.env.example` → `.env` (private). Example shape:

```env
TRADING_MODE=paper
USE_FIXTURES=false
DHAN_CLIENT_ID=
DHAN_ACCESS_TOKEN=
```

Leave credentials empty (or `USE_FIXTURES=true`) for offline fixtures.

### Entitlement note

Dhan credentials authenticate the account. Live quotes, option chains, and historical data also require an **active Dhan Data API subscription**. Auth alone is not data entitlement. On failure the system returns missing data — it does **not** invent LTP or OI.

### Operational behavior

| Concern | Behavior |
| --- | --- |
| Quote throttle | ≤ 1 batch request / second |
| Option chain cache | TTL ≥ 3s |
| Candles cache | TTL ≥ 60s |
| Expiry list | Session/day scale cache |
| LTP | Live last price keys only — never previous close substitutes |
| OI | Current OI keys only — never `previous_oi` |
| After hours, flat | No full market-data fan-out |
| After hours, open paper position | Mark / force-close quotes only |

### Typical chain flow

1. `expiry_list(under_security_id, 'IDX_I')`
2. Choose nearest **non-expired** expiry
3. `option_chain(under_security_id, 'IDX_I', expiry_iso)`
4. Parse `data.oc[strike].ce|pe` into `OptionQuote`

Underlying IDs used in code (index underlyings): NIFTY `13`, BankNifty `25` (stable identifiers, not expiring contracts).

### Optional global context

When `USE_GLOBAL_CONTEXT=true` and not on fixtures, `yfinance` may fetch macro proxies (USDINR, crude, gold, US indices, VIX, etc.) with ≥ 5 minute cache. Failures degrade to missing context.

### Dhan MCP boundary

Dhan publishes a first-party [MCP server](https://docs.dhanhq.co/mcp/) whose overall tool surface includes both market-data and trading capabilities. This repository deliberately does **not** bundle or enable that full connector: its runtime uses the narrower `DhanReadOnlyAdapter` so broker-order tools cannot become reachable accidentally. If an external MCP client is used for separate analysis, expose market-data tools only and keep it outside this engine's execution path.

---

## 2. Fixtures (offline)

`FixtureMarketData` + files under `src/data/fixtures/` provide deterministic offline context for demos and tests.

```text
python -m src.cli fixture-demo
python -m src.cli run-engine --fixtures
```

Fixture storage is isolated under `output/logs/fixture/`. Fixture P&L is **not** live evidence.

---

## 3. FastAPI surface (local research)

```text
python -m uvicorn src.api:app --port 8000
```

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness; `mode: PAPER ONLY` |
| GET | `/api/status` | Capital, risk, position, heartbeat |
| GET | `/api/context` | Market context snapshot |
| GET | `/api/strategies` | Strategy explanations |
| GET | `/api/position` | Open paper position |
| GET | `/api/trades` | Closed paper trades |
| GET | `/api/pnl` | Realized paper P&L summary |
| POST | `/api/kill-switch` | Local kill switch (localhost or admin key) |
| POST | `/api/fixture-cycle` | Demo only if `ENABLE_TEST_ENDPOINTS=true` |
| POST | `/api/backtest` | Research / synthetic smoke evaluation |

**There are no order placement, modify, or cancel endpoints.**

### Access control

- CORS defaults to `http://127.0.0.1:8000` and `http://localhost:8000`.
- Mutating routes: localhost **or** matching `X-Admin-Key` when `ADMIN_API_KEY` is set.
- Optional single background paper loop: `RUN_ENGINE_IN_API=true` — do not also run CLI `run-engine` against the same journal.

---

## 4. n8n → Google Sheets (optional)

### Artifact

[`automation/pnl-to-google-sheets-webhook.json`](../automation/pnl-to-google-sheets-webhook.json)

- Name: *Paper PnL to Google Sheets (INACTIVE TEMPLATE)*
- Ships with `"active": false`
- Placeholders: `REPLACE_WITH_WEBHOOK_ID`, `REPLACE_WITH_GOOGLE_SHEET_ID`, `REPLACE_WITH_CREDENTIAL_ID`
- Nodes: Webhook → Code (normalize) → Google Sheets append → Respond
- **No broker / order nodes**

### App configuration

```env
N8N_PNL_WEBHOOK_URL=https://your-n8n.example/webhook/paper-pnl
```

### Payload shape

On closed paper trade, `src/engine/webhook.py` POSTs JSON:

```json
{
  "event": "paper_trade_closed",
  "mode": "paper",
  "trade": { "...": "PaperTrade fields" }
}
```

Webhook failures are logged and ignored (paper journal remains source of truth).

### Setup steps

1. Import the JSON into n8n.
2. Attach your Google Sheets OAuth credential.
3. Set spreadsheet id and sheet name (`PaperTrades` by default in template).
4. Activate workflow; copy production webhook URL into `.env`.
5. Never commit real webhook secrets or spreadsheet ids to git.

---

## 5. Repo-local agent skills

Two maintenance skills are included under `.Codex/skills/`:

| Skill | Purpose |
| --- | --- |
| `paper-only-safety` | Protects the paper gate, denylist, secret hygiene, and no-profitability-claims boundary |
| `dhan-readonly-connector` | Guides changes to quotes, chains, candles, caching, and fail-closed Dhan data behavior |

They are development instructions, not runtime credentials or remote services. The broader official Dhan skill pack is not bundled because this repository intentionally excludes order-related capabilities.

---

## 6. What not to connect

| Do not add | Why |
| --- | --- |
| Dhan / broker order APIs | Violates paper-only design |
| Auto-login to trading terminals | Live execution risk |
| Active n8n with real secrets in repo | Secret leakage |
| Public internet exposure of mutating API without admin key | Abuse surface |

For public-repo hygiene, see [PUBLIC_DEPLOYMENT.md](PUBLIC_DEPLOYMENT.md).

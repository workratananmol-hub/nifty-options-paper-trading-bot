# Public deployment & GitHub Pages

This document describes **how to keep a public release safe**. It does **not** enable live trading.

**PAPER ONLY** — public hosting is for documentation and source. Runtime paper trading stays on the operator’s machine.

---

## What “public deployment” means here

| Publish | Do not publish |
| --- | --- |
| Source under `src/`, `tests/`, `automation/` template | Real `.env` credentials |
| User docs under `docs/` | `output/` journals, Excel, SQLite |
| `.env.example` placeholders | Access tokens, client secrets |
| Architecture image under `images/` | Private caches with account-specific data |
| CI workflows | Live order routers (none should exist) |

There is **no** production broker deployment path in this repository.

---

## GitHub Pages (docs site)

Workflow: [`.github/workflows/pages.yml`](../.github/workflows/pages.yml)

- Triggers on pushes that touch `docs/**`, the architecture image, or the workflow (or manual dispatch).
- Builds an isolated `_site/` artifact from **`docs/` plus the single public architecture image**.
- Verifies `docs/index.html` exists.
- Refuses deploy if forbidden file types appear under `docs/` (e.g. `.env`, `*.sqlite3`, `*.xlsx`, keys).
- Does **not** ship `output/` or root secrets.

### Local preview of the Pages page

Open `docs/index.html` in a browser, or serve the repository root statically so the shared `images/` asset resolves:

```powershell
# Windows example — any static server; no app secrets required
python -m http.server 8080
```

```bash
python -m http.server 8080
```

Then visit `http://127.0.0.1:8080/docs/`. The page uses **inline CSS/JS only** — no external trackers or CDNs.

### Operator checklist before enabling Pages

1. Repository Settings → Pages → Source: **GitHub Actions** (or your org’s equivalent).
2. Confirm `docs/index.html` is self-contained and free of secrets.
3. Confirm no runtime dumps were copied into `docs/`.
4. Confirm README and docs still say **PAPER ONLY** with no profitability claims.
5. Do **not** set production `DHAN_*` secrets as public repository variables.

---

## Public repository hygiene

### Required local setup (operators)

```text
cp .env.example .env   # or Copy-Item on Windows
# edit .env privately
```

- `.env` must remain gitignored.
- Never paste tokens into issues, PRs, or docs.
- Rotate any credential that was accidentally exposed.

### Pre-release validation

```text
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/check_public_release_safety.py
python -m compileall -q src tests
```

The safety script fails closed on:

- Broker order-placement call patterns under `src/` / `automation/`
- Execution method definitions on the Dhan adapter
- Secret-like basenames that should not be tracked
- Missing paper-mode hard gate in config

### CI

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs tests on supported Python versions. CI must not require live Dhan credentials; fixtures cover offline paths.

---

## Running the paper system (local only)

Public docs explain how **you** run paper research on a workstation. That is not a cloud auto-trader.

| Mode | Command | Network |
| --- | --- | --- |
| Offline demo | `python -m src.cli fixture-demo` | None required |
| Offline loop | `python -m src.cli run-engine --fixtures` | None required |
| Live data paper | `python -m src.cli run-engine` with Dhan env | Dhan Data API only |
| Local API | `uvicorn src.api:app --port 8000` | Localhost |

Optional n8n webhook posts **closed paper trades** to your automation host — still no orders.

### Do not

- Deploy FastAPI to the public internet without careful auth and network isolation (mutating routes exist for kill-switch/backtest).
- Run CLI `run-engine` and `RUN_ENGINE_IN_API=true` against the same SQLite journal concurrently.
- Point Pages or README at live journals under `output/`.
- Document “how to place real orders” — that capability is intentionally absent.

---

## Security references

- [SECURITY.md](../SECURITY.md) — reporting and secret hygiene
- [SETUP.md](SETUP.md) — credentials and rate limits
- [CONNECTORS.md](CONNECTORS.md) — Dhan RO + n8n
- [ARCHITECTURE.md](ARCHITECTURE.md) — safety boundaries
- [n8n-google-sheets.md](n8n-google-sheets.md) — paper webhook template

---

## Disclaimer for public visitors

This project is **research software**. Paper and backtest metrics are not live trading results and do not imply future returns. Nothing on the Pages site or in this repository is financial advice.

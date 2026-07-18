# Agent instructions — NIFTY paper options research bot

This file is for automated coding agents (Codex, Claude Code, Cursor, etc.) working in this repository.

## What this project is

Paper-only NIFTY 50 options **research** and **simulated** execution.

- Never places real broker orders
- Default offline path uses fixtures
- Optional Dhan integration is **market data only**
- Default simulated capital: **INR 100,000** with **1%** risk-per-trade and **8%** max premium allocation

## Hard safety rules (do not violate)

1. `TRADING_MODE=paper` only — hard gate in `src/config.py`. Refuse any other mode.
2. **Never** implement, stub for later, or call: `place_order`, `modify_order`, `cancel_order`, slice/super/forever orders, or convert position.
3. `DhanReadOnlyAdapter` must remain read-only. No execution attributes.
4. **Never** hardcode API keys, tokens, client secrets, or real account IDs. Use `.env` only; keep `.env.example` as placeholders.
5. **Never** commit, print, or paste secrets or contents of credential files.
6. **Never** claim profitability, guaranteed edge, or AI certainty.
7. Defined-risk **long options only**; no overnight holds; no naked short selling.
8. Do not initialize git remotes, push, publish credentials, or enable live trading “just for testing.”

## Stack

Python 3.14 (also CI-tested on 3.12+), FastAPI, pandas, openpyxl, optional `dhanhq` (data), optional `yfinance`.

## Layout

| Path | Purpose |
| --- | --- |
| `src/strategies/` | Strategy lab + contract selector |
| `src/data/` | Dhan RO adapter, fixtures, context |
| `src/engine/` | Paper engine, journal, Excel, webhook |
| `src/backtest/` | Walk-forward evaluator |
| `docs/` | User-facing docs + project page |
| `docs/audit/` | Internal review history (not product docs) |
| `automation/` | Inactive n8n Google Sheets template |
| `output/` | Runtime logs/cache/backtests (**gitignored**) |
| `.Codex/skills/` | Repo-local agent skills for safety boundaries |
| `scripts/` | Release safety checks |

## Commands agents should use

```text
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/check_public_release_safety.py
python -m src.cli fixture-demo
python -m src.cli run-engine --fixtures
python -m uvicorn src.api:app --port 8000
```

## Skills to load when relevant

- `.Codex/skills/paper-only-safety/SKILL.md` — paper gate, denylist, secrets
- `.Codex/skills/dhan-readonly-connector/SKILL.md` — read-only Dhan data rules

## Output destinations

- Trade logs → `output/logs/` (local only)
- Backtests → `output/backtests/` (local only)
- Never put runtime data into `docs/` for GitHub Pages

## Doc separation

- **User-facing:** `README.md`, `docs/SETUP.md`, `docs/RISK.md`, `docs/STRATEGY.md`, `docs/RESEARCH.md`, architecture/connectors/backtesting/deployment docs, `docs/index.html`
- **Internal audit/history:** `docs/audit/*` — preserve; do not present as product marketing

## When changing code

- Preserve existing behavior unless the task requires a change
- Prefer tests that fail closed
- Keep n8n workflow free of broker/order nodes
- Run `python -m pytest -q` before claiming done

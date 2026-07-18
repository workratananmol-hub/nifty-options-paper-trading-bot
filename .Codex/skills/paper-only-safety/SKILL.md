---
name: paper-only-safety
description: Maintain the hard paper-trading boundary — no broker orders, no secrets in git, TRADING_MODE=paper only.
---

# Paper-only safety skill

Use this skill whenever changing config, engine, API, CLI, adapters, automation, CI, or docs that touch execution or credentials.

## Non-negotiable

1. **Paper mode only.** `load_settings()` must raise if `TRADING_MODE != "paper"`.
2. **No order surface.** Never add or call:
   - `place_order` / `modify_order` / `cancel_order`
   - `place_slice_order` / `cancel_all` / `super_order` / `forever_order` / `convert_position`
   - Live executors, broker order routers, or n8n broker nodes
3. **No secrets in git.** Use `.env` locally; keep placeholders in `.env.example` only. Never print tokens.
4. **No profitability claims.** Paper P&L and backtests are research metrics, not guarantees.
5. **Defined-risk long options only.** No naked short selling; no overnight holds.

## Where the gates live

| Guard | Location |
| --- | --- |
| Config hard gate | `src/config.py` → `load_settings` |
| Dhan denylist | `src/data/dhan_adapter.py` → `FORBIDDEN_DHAN_METHODS` |
| Order-surface tests | `tests/test_safety_no_live_orders.py` |
| Config tests | `tests/test_config_gate.py` |
| Release scanner | `scripts/check_public_release_safety.py` |

## Agent checklist before finishing a change

```text
python -m pytest -q tests/test_safety_no_live_orders.py tests/test_config_gate.py
python scripts/check_public_release_safety.py
```

## Forbidden “helpful” expansions

- Adding a “disabled” live order method “for later”
- Loading `.env.example` as runtime config
- Committing `output/logs/*` as sample evidence
- Documenting steps to place real Dhan orders from this repo

## Allowed expansions

- Stricter risk gates, better audit logs, clearer fail-closed errors
- More fixtures and offline demos
- Docs that restate paper-only boundaries
- Webhooks that log **paper** trades only (no broker nodes)

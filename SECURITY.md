# Security Policy

## Research-only boundary

This repository is a **paper-trading research system**. It must never place, modify, or cancel real broker orders.

Hard constraints:

- `TRADING_MODE` must remain `paper` (enforced at startup in `src/config.py`).
- `DhanReadOnlyAdapter` is market-data only. It does **not** expose order methods.
- Do not add `place_order`, `modify_order`, `cancel_order`, or equivalent execution surfaces.
- Do not commit secrets, access tokens, client IDs with live credentials, or private keys.
- Do not publish `output/`, local journals, Excel ledgers, or `.env` files.

## Supported versions

Security fixes are accepted against the default branch of this repository. There is no live-trading product surface to patch.

## Reporting a vulnerability

Please **do not** open a public issue for credential leaks or exploitable remote endpoints.

Prefer responsible disclosure:

1. Open a **private** security advisory on GitHub if the repository enables them, **or**
2. Contact the repository maintainers through their preferred private channel listed on the GitHub profile/org.

Include:

- Description of the issue
- Affected paths / components
- Reproduction steps (without live credentials)
- Whether secrets were exposed

We will acknowledge reports when possible and prioritize fixes that protect users from accidental live trading or secret leakage.

## What is **not** a vulnerability

- Paper simulation losing simulated capital
- Strategies producing zero trades under strict risk gates
- Backtests refusing to declare a winner without sufficient evidence
- Missing optional market-data entitlements on a Dhan account

## Secret hygiene

| Allowed in git | Never in git |
| --- | --- |
| `.env.example` (placeholders only) | `.env`, tokens, API keys |
| Public docs and fixtures under `src/data/fixtures/` | `output/` journals, ledgers, caches |
| Inactive n8n template with `REPLACE_*` placeholders | Real spreadsheet IDs, OAuth secrets, webhook URLs with secrets |

If you accidentally commit a secret: rotate it immediately with the provider, remove it from history, and treat the old value as compromised.

## Order-surface policy

Any PR that introduces broker order placement, live execution adapters, or automation that can submit real orders will be rejected. Safety tests and the public-release safety gate are intended to fail closed on those patterns.

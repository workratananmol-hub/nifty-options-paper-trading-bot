---
name: dhan-readonly-connector
description: Rules for the read-only Dhan market-data connector — quotes, chains, candles only; never order APIs.
---

# Dhan read-only connector skill

Use when editing `src/data/dhan_adapter.py`, security master, market context, or Dhan-related docs/tests.

## Purpose

`DhanReadOnlyAdapter` supplies **market data** for paper research:

- Security master / instrument metadata
- Index spots, quotes, option chain
- Historical candles
- OI / IV / Greeks **when the vendor supplies them**

It must **never** place, modify, or cancel orders.

## Rules

1. Do **not** define execution methods on `DhanReadOnlyAdapter` (not even stubs).
2. Keep `FORBIDDEN_DHAN_METHODS` complete and mirrored in safety tests.
3. Never call `self._client.place_order` (or modify/cancel/slice/etc.).
4. Fail closed: missing LTP/OI/quotes → `None` / empty; **never fabricate** previous-close as LTP or `previous_oi` as current OI.
5. Respect cache/throttle defaults (quotes ≤1 req/s, chain ≥3s, candles ≥60s, global context ≥5 min).
6. Credentials come only from process env / local `.env` (`DHAN_CLIENT_ID`, `DHAN_ACCESS_TOKEN`). Never hardcode.
7. Auth alone is not data entitlement — document that an active **Dhan Data API** subscription is required for live quotes/chains/history.
8. Outside market hours with no open paper position: avoid unnecessary full context fetches (engine policy).

## Integration points

| Piece | Role |
| --- | --- |
| `create_market_data_source(settings)` | Fixtures vs Dhan selection |
| `MarketDataSource` protocol | Read-only surface for engine/context |
| Fixtures | Offline deterministic path when no credentials |

## Tests to run

```text
python -m pytest -q tests/test_dhan_option_chain.py tests/test_safety_no_live_orders.py
python scripts/check_public_release_safety.py
```

## Documentation duty

When changing the connector, update `docs/CONNECTORS.md` and restate:

- Paper fills only
- No order APIs
- Secrets never committed

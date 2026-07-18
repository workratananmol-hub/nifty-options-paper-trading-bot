# Independent review findings and final repair contract

Phase 2's test suite passed, but independent adversarial probes proved the following blockers. Fix them; do not weaken or delete existing safety tests.

## Proven blockers

1. `validate_opening_window()` returns `(True, "ok")` for raw 09:16 then 09:15 input because it sorts before checking order. `sessionize_candles()` silently hides duplicate minutes. A duplicate, out-of-order, malformed, or incomplete opening feed must fail closed.
2. Candle and backtest validators accept `inf`, negative volume, and impossible OHLC relationships.
3. A backtest with INR 10,000 accepted a 65-unit option entry whose premium notional exceeded INR 13,000. Backtest capital/risk behavior therefore does not represent the configured account.
4. `sufficient_for_winner()` can return `True` using an arbitrary Sharpe threshold without a real confidence interval or multiple-testing p-value. That violates the evidence contract.
5. The backtest has no contract identity or quote timestamps, so a data file can silently splice/roll option contracts or present stale quotes.
6. `OpeningRangeVwapBreakout` contains a no-op BankNifty `pass` and exports `bank_ok=True` even though no BankNifty confirmation occurred. `VwapMeanReversion` can trade with ADX missing when called directly.
7. The handwritten NSE holiday calendar is incomplete. It misses many official 2026 F&O holidays and the special 15-Jan-2026 closure.
8. Paper entry position and risk state are written in separate SQLite transactions, leaving crash-recovery inconsistency possible.

## Required fixes

### Live candle and strategy safety

- Reject duplicate and out-of-order raw candle minutes before sorting or deduplication. Keep cross-day filtering, but do not hide defects inside the selected current session.
- Require every OHLCV number to be finite; require nonnegative volume, `low <= open/close <= high`, and `low <= high`.
- Remove the fake BankNifty confirmation branch and `bank_ok` metadata entirely. Do not claim BankNifty confirmation unless a real tested gate is implemented.
- Direct strategy calls must fail closed when their documented mandatory regime inputs (especially ADX and ATR) are missing.
- Correct the NSE F&O calendar for all official 2026 holidays, including the special 15-Jan-2026 closure. For a year with no maintained calendar, unattended entry must fail closed with an explicit `calendar_unknown` state/reason. Document official source references.

### Evidence-safe backtest schema

In addition to existing columns, require:

- `ce_security_id`, `pe_security_id`
- `ce_expiry`, `pe_expiry`
- `ce_strike`, `pe_strike`
- `ce_quote_timestamp`, `pe_quote_timestamp`

Validate that:

- timestamps are finite/valid and strictly increasing (do not silently sort causal data);
- every row is a weekday regular NSE minute in 09:15-15:30 IST;
- quote timestamps are not in the future and are no older than a configurable maximum (default 60 seconds) relative to the row timestamp;
- contract identity, strike, and expiry are valid and stable within a session; explicit next-session rolls are allowed;
- expiry meets the configured minimum DTE;
- all spot/quote numbers are finite, quotes are positive and uncrossed, OHLC is internally consistent, volume is nonnegative, and quantity is a positive integer.

### Capital and risk fidelity

- Simulate sequential cash/equity from `starting_capital`; require option premium plus entry fees to fit cash.
- Apply configurable premium-allocation and stop-risk caps aligned with live `RiskDefaults` (safe defaults 8% allocation, 1% risk, 25% stop). Do not force a lot.
- Skip unaffordable/over-risk entries with explicit rejection counters in the result. Never include them as trades.
- Update equity after every exit and stop new entries if equity/cash is depleted.

### Statistical selection

- Remove the arbitrary square-root-Sharpe gate and the misleading `score_kind` from performance metrics.
- Store and expose actual chronological daily returns (not daily PnL mislabeled as returns), annualized Sharpe only when sample size is adequate, and uncertainty fields.
- Use a documented deterministic moving-block bootstrap (or an equivalently defensible implementation) for a one-sided lower confidence bound on mean daily return. Adjust alpha across the fixed candidate count using Bonferroni or Holm. Require adequate OOS and final-holdout trading-day samples (at least 30 each by default); otherwise fail closed with a precise missing-evidence reason.
- Candidate selection must use development/OOS evidence only. Select at most one provisional leader, then use the untouched final holdout exactly once as the final gate. Do not use every candidate's holdout result to choose the leader.
- Require all reported chronological OOS folds for the provisional leader to be positive and independently eligible. If robust inference/folds cannot be computed, `winner` must remain `null`.
- Synthetic smoke data is always ineligible.

### Persistence and hygiene

- Add one atomic journal transaction for entry: save open position + risk state + entry event together. Use it from `PaperEngine`.
- Keep atomic close behavior.
- Preserve paper-only guards, fixture isolation, rate limits, credential scrubbing, and all existing endpoints.
- Update tests and documentation. Do not edit `.env` or either example env file; Codex will reconcile templates separately.

## Acceptance criteria

- Add regression tests that reproduce all eight blockers and prove they are fixed.
- Full suite passes plus `compileall` and `pip check`.
- A direct oversized INR 10,000 adversarial backtest records zero oversized trades.
- Artificial metrics alone cannot bypass the statistical evidence gate.
- No live broker order method or endpoint exists.

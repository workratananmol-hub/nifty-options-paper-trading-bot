# Phase 2 build contract: evidence-safe options research

## Objective

Repair the remaining critical defects in the NIFTY paper-trading system and replace the misleading proxy backtest with an evidence-safe, direction-specific options backtest. The system remains paper-only and must contain no broker order-placement path.

## Required repairs

1. Interpret Dhan detailed-master derivative `TICK_SIZE` values correctly. The current feed reports `5.0000` for NIFTY/BANKNIFTY options while NSE contract specifications use a Rs 0.05 tick. Add explicit unit normalization and regression tests using a representative Dhan row.
2. Validate configuration after all programmatic overrides are applied. Invalid override values must fail closed.
3. In after-hours mark mode, fetch only data required to value/close the existing option position; do not fetch spot, candles, breadth, futures, global data, or a full chain.
4. Require a complete, single-session opening window. Missing, duplicate, malformed, non-monotonic, or cross-day opening candles must prevent OR/VWAP signals rather than silently using later bars.
5. Add a configurable minimum days-to-expiry gate. Default to excluding 0-DTE entries.
6. `regime_adaptive` must return no-trade when ADX is missing. Rename/document its numeric output as a heuristic score, not an AI probability or calibrated confidence.

## Backtest data contract

- Require timestamped intraday rows with spot OHLCV and distinct executable option quotes for both directions: `ce_bid`, `ce_ask`, `pe_bid`, `pe_ask`.
- Also require an explicit quantity or lot-size column; do not hardcode 65.
- Never substitute spot close for option premium. Never fabricate a spread for evaluation data.
- Reject missing, stale, crossed, non-positive, or incomplete quotes and invalid timestamps.
- Signals use information available through bar i only; entries occur no earlier than bar i+1 executable ask and exits at executable bid with costs/slippage.
- CE and PE trades must read different quote series, with a regression test proving their fills/PnL diverge.
- Reset indicators/opening range at each trading day. Do not carry positions across sessions. Force-close before the session ends and record the reason.

## Evidence and selection rules

- Split chronologically by trading day into non-overlapping development, out-of-sample, and untouched final-holdout partitions.
- Apply a purge/embargo at boundaries at least as long as the maximum holding horizon. No trade or signal window may overlap partitions.
- Track the number of candidate strategies/trials.
- Do not declare a winner unless minimum sample, costs, all folds, final holdout, and a documented multiple-testing/uncertainty gate pass. When robust inference cannot be computed, return `winner: null` with the missing-evidence reason.
- Synthetic smoke data may test mechanics only and must be labelled synthetic and ineligible for winner selection.
- Report chronological trade and daily-return metrics, drawdown, and uncertainty information. Do not call an uncalibrated heuristic a probability or AI model.

## Strategy behavior

- Keep candidate logic causal and session-local.
- Momentum/breakout candidates must fail closed when required volume/OI/ADX inputs are unavailable.
- Do not claim BankNifty, global, news, event, Greeks, OI-change, or breadth confirmation unless the field is actually consumed as a tested gate.
- Add a research feature/label export or inactive model interface if useful, but no learned strategy may activate without real training data, calibration, and final-holdout evidence.

## API and CLI

- `/api/backtest` without a real CSV must run only a labelled synthetic smoke check and must never return a winner.
- CLI help and docs must state the required data schema and evidence limitations.
- Keep fixture storage isolated. Keep mutating endpoints gated. Preserve the kill switch and all paper-only guards.

## Acceptance criteria

- All existing and new tests pass.
- New adversarial tests cover tick normalization, override validation, after-hours minimal calls, incomplete opening data, 0-DTE rejection, ADX-missing rejection, required option quote schema, direction-specific fills, session force-close, non-overlapping partitions, and synthetic winner ineligibility.
- `python -m pytest -q`, `python -m compileall -q src tests`, and `python -m pip check` pass.
- No real-order endpoint, broker order method, or secret is introduced.

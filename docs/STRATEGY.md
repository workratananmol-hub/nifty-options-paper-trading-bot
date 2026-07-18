# Strategy lab

## Candidates (paper research — not a profitability claim)

1. **`or_vwap_breakout`** — Opening-range high/low break with VWAP alignment; **ATR mandatory** (fail closed if missing); optional breadth/ADX/EMA confirmation. No BankNifty confirmation is claimed. Long CE or long PE only.
2. **`vwap_mean_reversion`** — Fade extensions from VWAP when ADX is not elevated. **ADX and ATR mandatory** (fail closed if missing).
3. **`oi_liquidity_momentum` / backtest `volume_oi_momentum`** — Direction from price/VWAP/EMA confirmed by PCR/OI walls/breadth (live strategy) or volume+OI (backtest series). **Missing OI ⇒ FLAT** (fail closed; never invent OI).
4. **`regime_adaptive` (default paper strategy)** — ADX **missing → no-trade**; ADX≥20 → breakout/OI momentum; lower ADX → mean reversion; always apply liquidity + event-risk + global VIX soft veto. Numeric outputs are **heuristic scores**, not calibrated probabilities.

Backtest evaluator runs the three causal series candidates by default (`or_vwap_breakout`, `vwap_mean_reversion`, `volume_oi_momentum`) and exposes all results. A **winner is declared only** after a chronological development/OOS/final-holdout evaluation with embargoes, adequate independent samples, multiple-testing correction, and bootstrap quality thresholds. Synthetic or short samples → **no winner**. Real historical walk-forward evidence with executable option quotes is required before treating any candidate as preferred — and even then results are research metrics, **not** a profitability guarantee.

## Contract selector

- Nearest valid expiry from chain (from security master / live chain — not hardcoded expiring IDs).
- CE/PE from signal direction.
- Prefer delta ≈ 0.35–0.60 when present.
- Fail closed on missing bid/ask, OI, volume, lot size; top-of-book required by default with qty ≥ one lot.
- Strict max spread (default **2%**); score + rejection reasons for auditability.

## Backtest evaluator (evidence-safe options)

**Required CSV schema:** `timestamp`, spot `open/high/low/close/volume`, direction-specific executable quotes `ce_bid/ce_ask/pe_bid/pe_ask`, contract identity (`ce_security_id`, `pe_security_id`, `ce_expiry`, `pe_expiry`, `ce_strike`, `pe_strike`), quote timestamps (`ce_quote_timestamp`, `pe_quote_timestamp`), and `quantity` (or `lot_size`). Spot close is **never** used as option premium; spreads are **never** fabricated. Missing/stale/crossed/non-positive/non-finite quotes or impossible OHLC → reject. Timestamps must be **strictly increasing** weekday regular-session minutes (no silent sort). Contract identity stable within a session; next-session rolls allowed.

- **Next-bar fills** (signal at `i`, enter at `i+1` ask; exit at bid + costs).
- CE and PE use **different** quote series.
- **Capital fidelity:** sequential cash from `starting_capital`; premium+fees must fit cash; premium-allocation / stop-risk caps (defaults 8% / 1% / 25% stop). Unaffordable entries skipped with rejection counters — never forced as trades.
- Session-local indicators; no overnight holds; time-exit at 15:10 IST by default.
- Chronological day partitions: development / out-of-sample / final holdout with purge/embargo ≥ max hold.
- Metrics: trades, net P&L, drawdown, profit factor, win rate, expectancy, chronological **daily equity returns** (not PnL mislabeled), annualized Sharpe only when sample adequate, bootstrap uncertainty fields. No arbitrary `score_kind` / square-root-Sharpe gate.
- Selection: provisional leader from **dev/OOS only**; untouched final holdout used **once** as the final gate. Moving-block bootstrap one-sided lower bound on mean OOS daily return with Bonferroni-adjusted alpha; default ≥30 OOS and holdout trading days.
- Synthetic smoke (API without CSV) is labelled and **never** declares a winner.
- Winner only if train + OOS + holdout sample/quality and robust inference pass; else `winner: null`.
- Strategy scores are **heuristic scores**, not probabilities or AI confidence.

## Not financial advice

Research tooling only. Past paper/backtest results do not imply live profitability.

# Final independent-review patch

The Phase 3 suite passed, but Codex reproduced these remaining defects. Apply only these targeted changes and add regression tests.

1. **Official 2026 F&O holiday correction.** NSE/FAOP/71777 lists Diwali-Balipratipada on **10-Nov-2026**, not 09-Nov-2026. Keep the Sunday 08-Nov note only if clearly labelled as the Muhurat/scheduled-holiday note; add 10-Nov and remove the incorrect 09-Nov closure. Prove `MarketSession.state(2026-11-10 10:00 IST)` is `HOLIDAY`.
2. **Strict research timestamps/calendar.** `validate_options_frame()` currently accepts sub-minute timestamps because the code executes `pass`. Reject non-zero seconds/microseconds. Also reject any row whose year returns `calendar_unknown`; do not use `is_nse_holiday()` alone. Add tests for both.
3. **Holdout uncertainty.** `sufficient_for_winner()` bootstraps OOS only. Codex reproduced a pass where holdout net PnL was positive but the holdout moving-block-bootstrap lower bound was negative. Require a positive one-sided holdout bootstrap lower bound too (with a documented final-test alpha; do not re-use candidate-selection shopping). Add the exact adverse alternating-return regression.
4. **Live/backtest time alignment.** Backtest entries must use the same safe window as live defaults: no entry before 09:35 and no entry after 14:30 IST. Force time exit at 15:10 IST (20 minutes before 15:30), not the last 15:30 bar. Make these constructor-configurable using the same minute defaults as `RiskDefaults`, validate their ranges, and test that an always-signal strategy creates no post-14:30 entry and no exit after 15:10.
5. **Atomic-entry in-memory rollback.** `PaperEngine` mutates in-memory risk before the SQLite atomic entry. If `open_position_atomic()` raises, restore the exact pre-entry risk state before re-raising/returning a failed entry. Add a fault-injection test.

Preserve all earlier fixes, paper-only safety, and current APIs. Do not edit env files or credentials. Run full pytest, compileall, and pip check.

"""Regression tests for docs/audit/FINAL_REVIEW_PATCH.md (five final findings)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.backtest.engine import (
    BacktestDataError,
    BacktestEngine,
    make_synthetic_options_df,
    validate_options_frame,
)
from src.backtest.metrics import (
    DEFAULT_HOLDOUT_ALPHA,
    Metrics,
    compute_metrics,
    moving_block_bootstrap_mean_lower,
    sufficient_for_winner,
)
from src.config import RiskDefaults
from src.engine.paper_engine import PaperEngine
from src.market.session import MarketSession, SessionState
from src.models.types import (
    ContractCandidate,
    Direction,
    OptionQuote,
    Signal,
    SignalAction,
    StrategyResult,
)

IST = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------------------
# Finding 1 — 2026 Diwali-Balipratipada is 10-Nov, not 09-Nov
# ---------------------------------------------------------------------------


def test_finding1_diwali_balipratipada_2026_11_10_is_holiday():
    ms = MarketSession()
    assert ms.is_holiday(date(2026, 11, 10))
    assert not ms.is_holiday(date(2026, 11, 9))  # incorrect prior closure removed
    noon = datetime(2026, 11, 10, 10, 0, tzinfo=IST)
    assert ms.state(noon) == SessionState.HOLIDAY


def test_finding1_nov8_2026_sunday_muhurat_note_still_listed():
    """Sunday 08-Nov remains as Muhurat/scheduled-holiday note only."""
    ms = MarketSession()
    assert date(2026, 11, 8).weekday() == 6  # Sunday
    assert ms.is_holiday(date(2026, 11, 8))


# ---------------------------------------------------------------------------
# Finding 2 — strict research timestamps + calendar_unknown reject
# ---------------------------------------------------------------------------


def _valid_row(ts: datetime, *, exp: str = "2026-03-12") -> dict:
    return {
        "timestamp": ts.isoformat(),
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.0,
        "volume": 1000,
        "ce_bid": 10.0,
        "ce_ask": 10.2,
        "pe_bid": 11.0,
        "pe_ask": 11.2,
        "quantity": 25,
        "ce_security_id": "CE-1",
        "pe_security_id": "PE-1",
        "ce_expiry": exp,
        "pe_expiry": exp,
        "ce_strike": 100.0,
        "pe_strike": 100.0,
        "ce_quote_timestamp": ts.isoformat(),
        "pe_quote_timestamp": ts.isoformat(),
    }


def test_finding2_rejects_sub_minute_timestamps():
    rows = []
    day = date(2026, 3, 10)
    for i in range(5):
        ts = datetime(day.year, day.month, day.day, 9, 15 + i, tzinfo=IST)
        rows.append(_valid_row(ts))
    # Inject non-zero seconds on row 2
    bad_ts = datetime(day.year, day.month, day.day, 9, 17, 30, tzinfo=IST)
    rows[2] = _valid_row(bad_ts)
    with pytest.raises(BacktestDataError, match="sub_minute_timestamp"):
        validate_options_frame(pd.DataFrame(rows))


def test_finding2_rejects_sub_minute_microseconds():
    rows = []
    day = date(2026, 3, 10)
    for i in range(5):
        ts = datetime(day.year, day.month, day.day, 9, 15 + i, tzinfo=IST)
        rows.append(_valid_row(ts))
    bad_ts = datetime(day.year, day.month, day.day, 9, 17, 0, 123456, tzinfo=IST)
    rows[2] = _valid_row(bad_ts)
    with pytest.raises(BacktestDataError, match="sub_minute_timestamp"):
        validate_options_frame(pd.DataFrame(rows))


def test_finding2_rejects_calendar_unknown_year():
    """Year without maintained calendar must fail closed (not only is_nse_holiday)."""
    rows = []
    day = date(2099, 6, 2)  # Tuesday, not in known holiday set
    assert day.weekday() < 5
    for i in range(5):
        ts = datetime(day.year, day.month, day.day, 9, 15 + i, tzinfo=IST)
        rows.append(_valid_row(ts, exp="2099-06-10"))
    with pytest.raises(BacktestDataError, match="calendar_unknown"):
        validate_options_frame(pd.DataFrame(rows))


# ---------------------------------------------------------------------------
# Finding 3 — holdout bootstrap lower bound required
# ---------------------------------------------------------------------------


def _metrics_from_daily(
    daily_pnls: list[float],
    *,
    starting_capital: float = 10_000.0,
    trades: int | None = None,
) -> Metrics:
    m = compute_metrics(
        daily_pnls if trades is None else ([1.0] * max(trades, 1)),
        starting_capital=starting_capital,
        daily_pnls=daily_pnls,
    )
    # Force trade count / net_pnl / PF so only bootstrap gate is under test when needed
    if trades is not None:
        m.trades = trades
        m.net_pnl = float(sum(daily_pnls))
        # Positive PF when net positive
        if m.net_pnl > 0:
            m.profit_factor = 2.0
        m.expectancy = m.net_pnl / max(trades, 1)
    return m


def test_finding3_holdout_positive_pnl_but_negative_bootstrap_fails():
    """Adverse alternating holdout returns: net PnL > 0 but bootstrap lower ≤ 0."""
    # OOS: steady small positive returns → bootstrap lower > 0
    oos_daily = [50.0] * 35  # strong positive
    # Holdout: alternating large +/-, slight positive net — high variance
    hold_daily = []
    for _ in range(20):
        hold_daily.append(100.0)
        hold_daily.append(-99.0)
    # 20*(100-99)=20 net positive over 40 days
    assert sum(hold_daily) > 0
    assert len(hold_daily) >= 30

    h_rets = compute_metrics(
        [1.0] * 15,
        starting_capital=10_000.0,
        daily_pnls=hold_daily,
    ).daily_returns
    assert h_rets is not None
    h_lower, h_reason = moving_block_bootstrap_mean_lower(
        h_rets, alpha=DEFAULT_HOLDOUT_ALPHA, seed=0xB00750D ^ 0xA11CE
    )
    assert h_reason == "ok" and h_lower is not None
    assert h_lower <= 0, f"fixture must keep holdout bootstrap lower ≤ 0, got {h_lower}"

    train = _metrics_from_daily([20.0] * 30, trades=25)
    test = _metrics_from_daily(oos_daily, trades=20)
    # Ensure OOS bootstrap would pass alone
    assert test.daily_returns is not None
    oos_lower, _ = moving_block_bootstrap_mean_lower(
        test.daily_returns, alpha=0.05, seed=0xC0FFEE ^ 0x9E37
    )
    assert oos_lower is not None and oos_lower > 0

    holdout = _metrics_from_daily(hold_daily, trades=15)
    assert holdout.net_pnl > 0

    ok, reason = sufficient_for_winner(
        train,
        test,
        holdout=holdout,
        n_trials=1,
        oos_trading_days=35,
        holdout_trading_days=40,
    )
    assert ok is False
    assert "holdout_bootstrap_mean_lower_non_positive" in reason


def test_finding3_holdout_alpha_is_fixed_not_n_trials_shopped():
    """Documented final-test alpha is independent of candidate-selection shopping."""
    assert DEFAULT_HOLDOUT_ALPHA == 0.05


# ---------------------------------------------------------------------------
# Finding 4 — live/backtest entry window + 15:10 force exit
# ---------------------------------------------------------------------------


def _full_session_options_df(day: date = date(2026, 3, 10)) -> pd.DataFrame:
    """Minute bars 09:15–15:30 IST with stable executable quotes."""
    exp = (day + timedelta(days=2)).isoformat()
    rows = []
    open_dt = datetime.combine(day, time(9, 15), tzinfo=IST)
    close_dt = datetime.combine(day, time(15, 30), tzinfo=IST)
    ts = open_dt
    m = 0
    while ts <= close_dt:
        ce = 10.0
        pe = 11.0
        rows.append(
            {
                "timestamp": ts.isoformat(),
                "open": 100.0,
                "high": 100.5,
                "low": 99.5,
                "close": 100.0,
                "volume": 1000 + m,
                "ce_bid": ce * 0.99,
                "ce_ask": ce * 1.01,
                "pe_bid": pe * 0.99,
                "pe_ask": pe * 1.01,
                "quantity": 1,
                "ce_security_id": "CE-1",
                "pe_security_id": "PE-1",
                "ce_expiry": exp,
                "pe_expiry": exp,
                "ce_strike": 100.0,
                "pe_strike": 100.0,
                "ce_quote_timestamp": ts.isoformat(),
                "pe_quote_timestamp": ts.isoformat(),
            }
        )
        ts += timedelta(minutes=1)
        m += 1
    return pd.DataFrame(rows)


def test_finding4_no_entry_after_1430_and_no_exit_after_1510():
    data = validate_options_frame(_full_session_options_df())

    def always_ce(hist, i):
        return "LONG_CE"

    eng = BacktestEngine(
        max_hold_bars=500,
        data_label="synthetic_smoke",
        stop_pct=90.0,
        target_pct=500.0,
        starting_capital=500_000.0,
        max_premium_allocation_pct=50.0,
        risk_per_trade_pct=50.0,
        # Explicit RiskDefaults-aligned windows
        entry_start_minutes_after_open=RiskDefaults.entry_start_minutes_after_open,
        entry_end_minutes_before_close=RiskDefaults.entry_end_minutes_before_close,
        time_exit_minutes_before_close=RiskDefaults.time_exit_minutes_before_close,
    )
    result = eng.run(data, always_ce, strategy_name="always", already_validated=True)
    assert result.trades, "expected at least one in-window trade"
    cutoff_entry = time(14, 30)
    cutoff_exit = time(15, 10)
    for t in result.trades:
        entry_ts = data.loc[t.entry_idx, "_ts"]
        exit_ts = data.loc[t.exit_idx, "_ts"]
        assert entry_ts.time() >= time(9, 35), f"entry before window: {entry_ts}"
        assert entry_ts.time() <= cutoff_entry, f"entry after 14:30: {entry_ts}"
        assert exit_ts.time() <= cutoff_exit, f"exit after 15:10: {exit_ts}"


def test_finding4_constructor_rejects_out_of_range_windows():
    with pytest.raises(ValueError, match="time_exit_minutes_before_close"):
        BacktestEngine(time_exit_minutes_before_close=0)
    with pytest.raises(ValueError, match="entry_start_minutes_after_open"):
        BacktestEngine(entry_start_minutes_after_open=999)


def test_finding4_defaults_match_risk_defaults():
    eng = BacktestEngine()
    assert eng.entry_start_minutes_after_open == RiskDefaults.entry_start_minutes_after_open
    assert eng.entry_end_minutes_before_close == RiskDefaults.entry_end_minutes_before_close
    assert eng.time_exit_minutes_before_close == RiskDefaults.time_exit_minutes_before_close


# ---------------------------------------------------------------------------
# Finding 5 — atomic-entry in-memory risk rollback
# ---------------------------------------------------------------------------


def test_finding5_atomic_entry_restores_risk_on_journal_failure(paper_settings, monkeypatch):
    from src.data.fixtures import FixtureMarketData, default_fixture_payload, ensure_fixture_files

    ensure_fixture_files()
    engine = PaperEngine(settings=paper_settings)
    now = datetime(2026, 3, 10, 10, 30, tzinfo=IST)
    engine.source = FixtureMarketData(payload=default_fixture_payload())
    engine.source.set_clock(now)

    cash_before = engine.risk.state.cash
    entries_before = engine.risk.state.entries_today
    open_before = engine.risk.state.open_positions
    realized_before = engine.risk.state.realized_pnl

    def boom(*_a, **_k):
        raise RuntimeError("injected_atomic_failure")

    monkeypatch.setattr(engine.journal, "open_position_atomic", boom)

    q = OptionQuote(
        security_id="FCE22400",
        symbol="NIFTY10MAR2622400CE",
        option_type="CE",
        strike=22400.0,
        expiry=date(2026, 3, 12),
        bid=100.0,
        ask=101.5,
        ltp=100.75,
        oi=10_000,
        volume=2000,
        delta=0.45,
        lot_size=65,
        top_bid_qty=2000,
        top_ask_qty=2000,
        timestamp=now,
    )
    sel = ContractCandidate(quote=q, score=1.0, accepted=True, reasons=["test"])
    strat_result = StrategyResult(
        signal=Signal(
            action=SignalAction.ENTER,
            direction=Direction.LONG_CE,
            heuristic_score=1.0,
            strategy="test",
            rationale="force",
            timestamp=now,
        ),
        selected=sel,
        rejected=False,
        rejection_reasons=[],
    )
    out = engine._try_enter(strat_result, now)
    assert out.get("entered") is False
    assert any("atomic_entry_failed" in r for r in out.get("reasons", []))
    # Exact pre-entry risk restored (including zero open_positions)
    assert engine.risk.state.cash == pytest.approx(cash_before)
    assert engine.risk.state.entries_today == entries_before
    assert engine.risk.state.open_positions == open_before
    assert engine.risk.state.realized_pnl == pytest.approx(realized_before)
    assert engine.journal.get_open_position() is None

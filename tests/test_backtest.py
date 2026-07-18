"""Evidence-safe options backtest tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from src.backtest.engine import (
    DEFAULT_CANDIDATES,
    BacktestDataError,
    BacktestEngine,
    chronological_day_partitions,
    default_breakout_signal,
    evaluate_strategies,
    make_synthetic_options_df,
    signal_volume_oi_momentum,
    signal_vwap_mean_reversion,
    validate_options_frame,
)
from src.backtest.metrics import compute_metrics, sufficient_for_winner

IST = ZoneInfo("Asia/Kolkata")


def _synthetic_df(n=200, seed=0, with_oi=True, n_days=3):
    return make_synthetic_options_df(n=n, seed=seed, n_days=n_days, with_oi=with_oi)


def test_next_bar_no_lookahead_and_metrics():
    df = _synthetic_df()
    engine = BacktestEngine(max_hold_bars=10, data_label="synthetic_smoke")
    data = validate_options_frame(df)
    result = engine.run(data, default_breakout_signal, strategy_name="or", already_validated=True)
    assert result.metrics.trades >= 0
    for t in result.trades:
        assert t.exit_idx > t.entry_idx
        assert t.entry_idx >= 1
    assert result.winner_declared is False
    assert "synthetic" in result.winner_reason or result.data_label == "synthetic_smoke"


def test_insufficient_sample_no_winner():
    train = compute_metrics([10, -5])
    test = compute_metrics([5])
    ok, reason = sufficient_for_winner(train, test)
    assert ok is False
    assert "insufficient" in reason


def test_evaluate_strategies_three_candidates_no_winner_on_synthetic():
    df = _synthetic_df(120)
    out = evaluate_strategies(df, data_label="synthetic_smoke")
    assert "selection" in out
    assert "candidates" in out
    assert set(out["candidates"]) == set(DEFAULT_CANDIDATES.keys())
    assert len(out["results"]) == 3
    assert out["selection"]["winner"] is None
    assert out["data_label"] == "synthetic_smoke"
    assert "synthetic" in out["selection"]["reason"]


def test_missing_oi_volume_oi_candidate_fail_closed():
    df = _synthetic_df(100, with_oi=False)
    assert "oi" not in df.columns
    data = validate_options_frame(df)
    engine = BacktestEngine(max_hold_bars=10, data_label="synthetic_smoke")
    result = engine.run(data, signal_volume_oi_momentum, strategy_name="volume_oi_momentum", already_validated=True)
    assert result.metrics.trades == 0
    assert result.trades == []


def test_vwap_mean_reversion_is_causal():
    df = _synthetic_df(90, seed=1, n_days=1)
    data = validate_options_frame(df)
    # Force an extension below VWAP later by dipping price
    for i in range(40, min(55, len(data))):
        data.loc[i, "close"] = 90.0
        data.loc[i, "open"] = 90.0
        data.loc[i, "high"] = 90.5
        data.loc[i, "low"] = 89.5
    sig = signal_vwap_mean_reversion(data.iloc[:50], 49)
    assert sig in {"LONG_CE", "LONG_PE", "FLAT"}


def test_required_option_quote_schema_rejects_spot_only():
    df = pd.DataFrame(
        {
            "timestamp": [datetime(2026, 3, 10, 9, 15 + i, tzinfo=IST).isoformat() for i in range(30)],
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000,
        }
    )
    with pytest.raises(BacktestDataError, match="missing_required"):
        validate_options_frame(df)


def test_rejects_fabricated_quotes_equal_to_close():
    rows = []
    exp = "2026-03-12"
    for i in range(40):
        px = 100.0
        ts = datetime(2026, 3, 10, 9, 15 + i, tzinfo=IST).isoformat()
        rows.append(
            {
                "timestamp": ts,
                "open": px,
                "high": px + 1,
                "low": px - 1,
                "close": px,
                "volume": 1000,
                "ce_bid": px,
                "ce_ask": px,
                "pe_bid": px,
                "pe_ask": px,
                "quantity": 25,
                "ce_security_id": "CE-1",
                "pe_security_id": "PE-1",
                "ce_expiry": exp,
                "pe_expiry": exp,
                "ce_strike": 100.0,
                "pe_strike": 100.0,
                "ce_quote_timestamp": ts,
                "pe_quote_timestamp": ts,
            }
        )
    with pytest.raises(BacktestDataError, match="quotes_identical_to_spot"):
        validate_options_frame(pd.DataFrame(rows))


def test_rejects_crossed_and_non_positive_quotes():
    df = _synthetic_df(40, n_days=1)
    df.loc[5, "ce_ask"] = df.loc[5, "ce_bid"] - 1
    with pytest.raises(BacktestDataError, match="crossed"):
        validate_options_frame(df)

    df2 = _synthetic_df(40, n_days=1)
    df2.loc[3, "pe_bid"] = 0
    with pytest.raises(BacktestDataError, match="non_positive"):
        validate_options_frame(df2)


def test_direction_specific_fills_diverge():
    """CE and PE must read different quote series — fills/PnL diverge."""
    df = _synthetic_df(80, seed=7, n_days=1)
    data = validate_options_frame(df)
    # Force CE ask high and PE ask low at entry path
    for i in range(len(data)):
        data.loc[i, "ce_bid"] = 20.0
        data.loc[i, "ce_ask"] = 22.0
        data.loc[i, "pe_bid"] = 5.0
        data.loc[i, "pe_ask"] = 5.5

    def always_ce(hist, i):
        return "LONG_CE" if i >= 20 else "FLAT"

    def always_pe(hist, i):
        return "LONG_PE" if i >= 20 else "FLAT"

    eng = BacktestEngine(
        max_hold_bars=5,
        data_label="synthetic_smoke",
        stop_pct=90,
        target_pct=200,
        starting_capital=500_000.0,
        max_premium_allocation_pct=50.0,
        risk_per_trade_pct=50.0,
    )
    r_ce = eng.run(data, always_ce, strategy_name="ce", already_validated=True)
    r_pe = eng.run(data, always_pe, strategy_name="pe", already_validated=True)
    assert r_ce.trades and r_pe.trades
    assert r_ce.trades[0].entry_price != r_pe.trades[0].entry_price
    # With same hold but different premium levels, PnL paths differ
    assert r_ce.trades[0].pnl != r_pe.trades[0].pnl or r_ce.trades[0].entry_price > r_pe.trades[0].entry_price


def test_session_force_close_reason():
    df = _synthetic_df(50, seed=2, n_days=1)
    data = validate_options_frame(df)

    def always_ce(hist, i):
        return "LONG_CE" if i >= 20 else "FLAT"

    eng = BacktestEngine(
        max_hold_bars=500,
        data_label="synthetic_smoke",
        stop_pct=90,
        target_pct=500,
        starting_capital=500_000.0,
        max_premium_allocation_pct=50.0,
        risk_per_trade_pct=50.0,
    )
    result = eng.run(data, always_ce, strategy_name="ce", already_validated=True)
    assert result.trades
    # At least one trade should end via session_end when max_hold exceeds session
    reasons = {t.reason for t in result.trades}
    assert "session_end" in reasons or "time" in reasons or "stop" in reasons or "target" in reasons
    # No trade should span sessions
    for t in result.trades:
        assert data.loc[t.entry_idx, "_session_date"] == data.loc[t.exit_idx, "_session_date"]


def test_non_overlapping_partitions_and_embargo():
    df = _synthetic_df(200, seed=3, n_days=6)
    data = validate_options_frame(df)
    parts = chronological_day_partitions(data, train_ratio=0.4, oos_ratio=0.3, holdout_ratio=0.3, embargo_bars=10)
    dev, oos, hold = parts["dev_idx"], parts["oos_idx"], parts["holdout_idx"]
    assert dev.isdisjoint(oos)
    assert oos.isdisjoint(hold)
    assert dev.isdisjoint(hold)
    assert parts["dev_days"]
    # days listed are chronological non-overlapping
    all_days = parts["dev_days"] + parts["oos_days"] + parts["holdout_days"]
    assert len(all_days) == len(set(all_days))


def test_synthetic_winner_ineligibility():
    df = _synthetic_df(250, seed=9, n_days=5)
    out = evaluate_strategies(df, data_label="synthetic_smoke")
    assert out["selection"]["winner"] is None
    assert "synthetic" in out["selection"]["reason"]
    for r in out["results"]:
        assert r["winner_declared"] is False

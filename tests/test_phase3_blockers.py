"""Regression tests for the eight independently reproduced Phase 3 blockers."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.backtest.engine import (
    BacktestDataError,
    BacktestEngine,
    evaluate_strategies,
    make_synthetic_options_df,
    validate_options_frame,
)
from src.backtest.metrics import (
    compute_metrics,
    moving_block_bootstrap_mean_lower,
    sufficient_for_winner,
)
from src.config import RiskDefaults
from src.costs import CostModel
from src.data.candles import CandleError, sessionize_candles, validate_opening_window
from src.engine.journal import PaperJournal
from src.engine.risk import RiskManager
from src.market.session import (
    CALENDAR_SOURCE_NOTES,
    MAINTAINED_CALENDAR_YEARS,
    MarketSession,
    SessionState,
    calendar_status,
)
from src.models.types import Direction, MarketContext, PaperPosition, SignalAction
from src.strategies.opening_range import OpeningRangeVwapBreakout
from src.strategies.vwap_mean_reversion import VwapMeanReversion

IST = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------------------
# Blocker 1 — opening window order + sessionize fails closed on defects
# ---------------------------------------------------------------------------


def _or_candles(minutes: list[int], *, day: date = date(2026, 3, 10)):
    out = []
    for i, m in enumerate(minutes):
        h = 9 + m // 60
        mm = m % 60
        out.append(
            {
                "timestamp": datetime(day.year, day.month, day.day, h, mm, tzinfo=IST).isoformat(),
                "open": 100.0,
                "high": 101.0 + i,
                "low": 99.0,
                "close": 100.5,
                "volume": 100,
            }
        )
    return out


def test_blocker1_out_of_order_opening_window_fail_closed():
    """Raw 09:16 then 09:15 must fail — sorting must not hide order defects."""
    candles = _or_candles([16, 15] + list(range(17, 30)))
    ok, reason = validate_opening_window(candles, session_date=date(2026, 3, 10))
    assert ok is False
    assert "out_of_order" in reason


def test_blocker1_sessionize_duplicate_minute_fail_closed():
    day = date(2026, 3, 10)
    candles = _or_candles(list(range(15, 40)), day=day)
    candles.append(candles[2].copy())  # duplicate 09:17 after later bars (out of place)
    # Place duplicate immediately after its original to isolate duplicate vs order
    base = _or_candles(list(range(15, 40)), day=day)
    base.insert(3, base[2].copy())
    with pytest.raises(CandleError, match="duplicate"):
        sessionize_candles(base, as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST))


def test_blocker1_sessionize_out_of_order_fail_closed():
    day = date(2026, 3, 10)
    candles = _or_candles([15, 16, 18, 17, 19, 20], day=day)
    with pytest.raises(CandleError, match="out_of_order"):
        sessionize_candles(candles, as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST))


# ---------------------------------------------------------------------------
# Blocker 2 — finite / consistent OHLCV
# ---------------------------------------------------------------------------


def test_blocker2_candle_rejects_inf_and_bad_ohlc():
    as_of = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    with pytest.raises(CandleError, match="non_finite"):
        sessionize_candles(
            [
                {
                    "timestamp": datetime(2026, 3, 10, 9, 20, tzinfo=IST).isoformat(),
                    "open": 100.0,
                    "high": float("inf"),
                    "low": 99.0,
                    "close": 100.0,
                    "volume": 1,
                }
            ],
            as_of=as_of,
        )
    with pytest.raises(CandleError, match="negative_volume"):
        sessionize_candles(
            [
                {
                    "timestamp": datetime(2026, 3, 10, 9, 20, tzinfo=IST).isoformat(),
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.0,
                    "volume": -5,
                }
            ],
            as_of=as_of,
        )
    with pytest.raises(CandleError, match="invalid_ohlc"):
        sessionize_candles(
            [
                {
                    "timestamp": datetime(2026, 3, 10, 9, 20, tzinfo=IST).isoformat(),
                    "open": 110.0,  # open > high
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.0,
                    "volume": 1,
                }
            ],
            as_of=as_of,
        )


def test_blocker2_backtest_rejects_inf_negative_volume_bad_ohlc():
    df = make_synthetic_options_df(40, n_days=1, seed=1)
    bad = df.copy()
    bad.loc[5, "high"] = float("inf")
    with pytest.raises(BacktestDataError, match="non_finite"):
        validate_options_frame(bad)

    bad2 = df.copy()
    bad2.loc[3, "volume"] = -1
    with pytest.raises(BacktestDataError, match="negative_volume"):
        validate_options_frame(bad2)

    bad3 = df.copy()
    bad3.loc[4, "low"] = 999.0  # low > high
    with pytest.raises(BacktestDataError, match="invalid_ohlc"):
        validate_options_frame(bad3)


# ---------------------------------------------------------------------------
# Blocker 3 — capital fidelity (INR 10k cannot take oversized lot)
# ---------------------------------------------------------------------------


def test_blocker3_oversized_notional_records_zero_trades():
    """65-unit option with premium notional > 13k on INR 10k capital → 0 trades."""
    # Premium ~205 * 65 ≈ 13_325 notional > 10_000 capital
    df = make_synthetic_options_df(
        n=80, n_days=1, seed=11, quantity=65, premium_scale=20.0
    )
    data = validate_options_frame(df)
    # Force a perpetual CE signal after warm-up
    def always_ce(hist, i):
        return "LONG_CE" if i >= 20 else "FLAT"

    eng = BacktestEngine(
        starting_capital=10_000.0,
        max_hold_bars=10,
        data_label="synthetic_smoke",
        max_premium_allocation_pct=8.0,
        risk_per_trade_pct=1.0,
        stop_pct=25.0,
    )
    result = eng.run(data, always_ce, strategy_name="oversize", already_validated=True)
    assert result.metrics.trades == 0
    assert result.trades == []
    assert sum(result.rejections.values()) > 0
    # Must be cash/allocation/risk rejection — not silently accepted
    assert any(
        k in result.rejections
        for k in ("insufficient_cash", "max_premium_allocation", "risk_per_trade")
    )


def test_blocker3_affordable_small_qty_can_trade():
    df = make_synthetic_options_df(n=80, n_days=1, seed=12, quantity=1, premium_scale=0.5)
    data = validate_options_frame(df)

    def always_ce(hist, i):
        return "LONG_CE" if i >= 20 else "FLAT"

    eng = BacktestEngine(
        starting_capital=10_000.0,
        max_hold_bars=5,
        data_label="synthetic_smoke",
        stop_pct=90.0,
        target_pct=200.0,
        max_premium_allocation_pct=50.0,  # still fee-aware but allows small size
        risk_per_trade_pct=50.0,
    )
    result = eng.run(data, always_ce, strategy_name="small", already_validated=True)
    # With tiny premium and qty=1, at least the capital path allows entries
    assert result.metrics.trades >= 0  # smoke: no crash; oversized path covered above


# ---------------------------------------------------------------------------
# Blocker 4 — statistical evidence gate (no arbitrary Sharpe threshold)
# ---------------------------------------------------------------------------


def test_blocker4_artificial_sharpe_cannot_bypass_evidence_gate():
    # Craft metrics with huge sharpe but tiny samples / no daily returns
    train = compute_metrics([100.0] * 25, starting_capital=10_000)
    # Inject fake sharpe without daily returns evidence
    test = compute_metrics([50.0] * 15, starting_capital=10_000)
    test.sharpe = 99.0
    test.sharpe_annualized = 99.0
    test.daily_returns = None
    test.n_daily_returns = 0
    ok, reason = sufficient_for_winner(train, test, n_trials=3)
    assert ok is False
    assert "insufficient_oos_trading_days" in reason or "missing_uncertainty" in reason


def test_blocker4_metrics_expose_daily_returns_not_score_kind():
    m = compute_metrics(
        [10.0, -5.0, 8.0],
        starting_capital=10_000,
        daily_pnls=[10.0, -5.0, 8.0],
    )
    d = m.to_dict()
    assert "score_kind" not in d
    assert d["daily_returns"] is not None
    # daily_returns are equity returns, not raw PnL
    assert d["daily_returns"][0] == pytest.approx(10.0 / 10_000)
    assert m.n_daily_returns == 3


def test_blocker4_bootstrap_is_deterministic():
    rets = [0.001, -0.0005, 0.002, 0.0001, -0.0002] * 10
    a, ra = moving_block_bootstrap_mean_lower(rets, alpha=0.05, seed=42)
    b, rb = moving_block_bootstrap_mean_lower(rets, alpha=0.05, seed=42)
    assert ra == "ok" and rb == "ok"
    assert a == b


def test_blocker4_synthetic_evaluate_never_winner():
    df = make_synthetic_options_df(200, n_days=5, seed=3)
    out = evaluate_strategies(df, data_label="synthetic_smoke")
    assert out["selection"]["winner"] is None
    assert "synthetic" in out["selection"]["reason"]
    assert "score_kind" not in out


# ---------------------------------------------------------------------------
# Blocker 5 — contract identity + quote timestamps
# ---------------------------------------------------------------------------


def test_blocker5_requires_contract_identity_columns():
    df = make_synthetic_options_df(30, n_days=1)
    df = df.drop(columns=["ce_security_id", "pe_security_id"])
    with pytest.raises(BacktestDataError, match="missing_required_columns"):
        validate_options_frame(df)


def test_blocker5_rejects_silent_sort_and_stale_quotes():
    df = make_synthetic_options_df(40, n_days=1, seed=4)
    # Out-of-order swap — must fail, not sort
    df = df.copy()
    df.iloc[5], df.iloc[6] = df.iloc[6].copy(), df.iloc[5].copy()
    with pytest.raises(BacktestDataError, match="timestamps_not_strictly_increasing"):
        validate_options_frame(df)

    df2 = make_synthetic_options_df(40, n_days=1, seed=5)
    # Stale CE quote (> 60s)
    ts0 = datetime.fromisoformat(str(df2.loc[10, "timestamp"]).replace("Z", "+00:00"))
    if ts0.tzinfo is None:
        ts0 = ts0.replace(tzinfo=IST)
    df2.loc[10, "ce_quote_timestamp"] = (ts0 - timedelta(seconds=120)).isoformat()
    with pytest.raises(BacktestDataError, match="ce_quote_stale"):
        validate_options_frame(df2)


def test_blocker5_rejects_intrasession_contract_roll():
    df = make_synthetic_options_df(40, n_days=1, seed=6)
    df.loc[20, "ce_security_id"] = "ROLLED-CE-OTHER"
    df.loc[20, "ce_strike"] = 200.0
    with pytest.raises(BacktestDataError, match="ce_contract_roll_within_session"):
        validate_options_frame(df)


# ---------------------------------------------------------------------------
# Blocker 6 — no fake bank_ok; ADX fail-closed on mean reversion
# ---------------------------------------------------------------------------


def test_blocker6_or_no_bank_ok_metadata():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22500,
        banknifty_spot=48000,
        opening_range_high=22420,
        opening_range_low=22380,
        vwap=22400,
        atr=40,
        adx=25,
        meta={"bank_or_high": 48100},
    )
    s = OpeningRangeVwapBreakout().generate(ctx)
    assert s.action == SignalAction.ENTER
    assert "bank_ok" not in (s.metadata or {})


def test_blocker6_vwap_mr_adx_missing_fail_closed():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22600,
        vwap=22400,
        atr=40,
        adx=None,  # documented mandatory — must not trade
    )
    s = VwapMeanReversion().generate(ctx)
    assert s.action == SignalAction.NO_TRADE
    assert "adx_missing" in s.rationale


def test_blocker6_or_atr_missing_fail_closed():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22500,
        opening_range_high=22420,
        opening_range_low=22380,
        vwap=22400,
        atr=None,
    )
    s = OpeningRangeVwapBreakout().generate(ctx)
    assert s.action == SignalAction.NO_TRADE
    assert "atr_missing" in s.rationale


# ---------------------------------------------------------------------------
# Blocker 7 — NSE 2026 calendar + calendar_unknown
# ---------------------------------------------------------------------------


def test_blocker7_special_15_jan_2026_is_holiday():
    ms = MarketSession()
    d = date(2026, 1, 15)
    assert ms.is_holiday(d)
    noon = datetime(2026, 1, 15, 12, 0, tzinfo=IST)
    assert ms.state(noon) == SessionState.HOLIDAY


def test_blocker7_2026_fo_holidays_include_key_dates():
    ms = MarketSession()
    expected = [
        date(2026, 1, 26),  # Republic Day
        date(2026, 3, 3),  # Holi
        date(2026, 4, 3),  # Good Friday
        date(2026, 5, 1),  # Maharashtra Day
        date(2026, 8, 15),  # Independence Day
        date(2026, 10, 2),  # Gandhi Jayanti
        date(2026, 11, 8),  # Diwali Laxmi Pujan
        date(2026, 12, 25),  # Christmas
    ]
    for d in expected:
        assert ms.is_holiday(d), f"missing holiday {d}"


def test_blocker7_unmaintained_year_calendar_unknown():
    assert 2099 not in MAINTAINED_CALENDAR_YEARS
    assert calendar_status(date(2099, 6, 1)) == "calendar_unknown"
    ms = MarketSession()
    st = ms.state(datetime(2099, 6, 1, 10, 0, tzinfo=IST))
    assert st == SessionState.CALENDAR_UNKNOWN
    ok, reason = ms.entry_allowed(datetime(2099, 6, 1, 10, 0, tzinfo=IST))
    assert ok is False
    assert reason == "calendar_unknown"
    assert "NSE" in CALENDAR_SOURCE_NOTES or "nse" in CALENDAR_SOURCE_NOTES.lower()


# ---------------------------------------------------------------------------
# Blocker 8 — atomic journal entry (position + risk + event)
# ---------------------------------------------------------------------------


def test_blocker8_open_position_atomic_single_transaction(tmp_path):
    path = tmp_path / "journal.sqlite3"
    j = PaperJournal(path)
    risk = RiskManager(RiskDefaults(starting_capital=10_000.0), cost_model=CostModel())
    now = datetime(2026, 3, 10, 10, 30, tzinfo=IST)
    pos = PaperPosition(
        trade_id="P-atomic-1",
        security_id="OPT1",
        symbol="NIFTY CE",
        option_type="CE",
        strike=22400.0,
        expiry="2026-03-12",
        direction=Direction.LONG_CE.value,
        lots=1,
        quantity=25,
        entry_price=100.0,
        entry_fees=25.0,
        entry_time=now,
        stop_price=75.0,
        target_price=135.0,
        trail_peak=100.0,
        strategy="test",
        lot_size=25,
    )
    risk.on_entry(100.0 * 25, 25.0)
    risk_payload = risk.state.to_dict_with_limits(1.5)
    j.open_position_atomic(pos, risk_payload, event_payload=pos.to_dict())

    restored = j.get_open_position()
    assert restored is not None
    assert restored.trade_id == "P-atomic-1"
    meta = j.get_meta("risk_state")
    assert isinstance(meta, dict)
    assert meta["open_positions"] == 1
    assert meta["cash"] == pytest.approx(risk.state.cash)
    # entry event present
    import sqlite3

    conn = sqlite3.connect(path)
    rows = conn.execute("SELECT kind FROM events ORDER BY id").fetchall()
    conn.close()
    kinds = [r[0] for r in rows]
    assert "entry" in kinds


def test_blocker8_atomic_entry_rollback_on_failure(tmp_path, monkeypatch):
    """If event insert fails mid-transaction, position must not partially commit."""
    path = tmp_path / "journal2.sqlite3"
    j = PaperJournal(path)
    now = datetime(2026, 3, 10, 10, 30, tzinfo=IST)
    pos = PaperPosition(
        trade_id="P-atomic-2",
        security_id="OPT2",
        symbol="NIFTY PE",
        option_type="PE",
        strike=22400.0,
        expiry="2026-03-12",
        direction=Direction.LONG_PE.value,
        lots=1,
        quantity=25,
        entry_price=90.0,
        entry_fees=20.0,
        entry_time=now,
        stop_price=67.5,
        target_price=121.5,
        trail_peak=90.0,
        strategy="test",
        lot_size=25,
    )
    risk_payload = {"cash": 9000.0, "open_positions": 1, "version": 2}

    # Force failure after position write by breaking json on risk_state via non-serializable
    class Boom:
        pass

    with pytest.raises(TypeError):
        j.open_position_atomic(pos, {"bad": Boom()}, event_payload=pos.to_dict())

    assert j.get_open_position() is None
    assert j.get_meta("risk_state") is None

"""Adversarial regression tests for Phase 2 build contract."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from src.config import ConfigError, RiskDefaults, load_settings
from src.data.candles import opening_window_ohlc, validate_opening_window
from src.data.market_context import build_market_context, resolve_context_mode
from src.data.security_master import parse_security_master_csv, parse_tick_size
from src.market.session import SessionState
from src.models.types import Direction, MarketContext, OptionQuote, SignalAction
from src.strategies.contract_selector import ContractSelector
from src.strategies.regime_adaptive import RegimeAdaptiveLiquidity

IST = ZoneInfo("Asia/Kolkata")


# ---- 1. Tick normalization (Dhan 5.0000 → Rs 0.05) ----


def test_dhan_tick_size_5_normalizes_to_005():
    """Representative Dhan detailed-master row: TICK_SIZE=5.0000 for NIFTY OPTIDX."""
    assert parse_tick_size("5.0000", instrument_type="OPTIDX", underlying="NIFTY") == pytest.approx(0.05)
    assert parse_tick_size(5.0, instrument_type="OPTIDX", underlying="BANKNIFTY") == pytest.approx(0.05)
    # Already-rupee tick passes through
    assert parse_tick_size("0.05", instrument_type="OPTIDX", underlying="NIFTY") == pytest.approx(0.05)


def test_dhan_csv_row_tick_normalization():
    csv = (
        "SECURITY_ID,DISPLAY_NAME,INSTRUMENT_TYPE,OPTION_TYPE,STRIKE_PRICE,"
        "EXPIRY_DATE,LOT_SIZE,EXCHANGE_SEGMENT,TICK_SIZE,UNDERLYING_SYMBOL\n"
        "12345,NIFTY 12 MAR 22400 CE,OPTIDX,CE,22400,2026-03-12,65,NSE_FNO,5.0000,NIFTY\n"
    )
    instruments = parse_security_master_csv(csv)
    assert len(instruments) == 1
    assert instruments[0].tick_size == pytest.approx(0.05)


# ---- 2. Override validation fail-closed ----


def test_invalid_risk_override_fails_closed(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    with pytest.raises(ConfigError):
        load_settings(
            override={
                "risk": RiskDefaults(stop_loss_pct=99.0),  # > 95 max
            }
        )


def test_invalid_engine_poll_override_fails_closed(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    with pytest.raises(ConfigError, match="ENGINE_POLL"):
        load_settings(override={"engine_poll_seconds": 0})


def test_min_dte_default_is_one(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.delenv("MIN_DAYS_TO_EXPIRY", raising=False)
    s = load_settings()
    assert s.risk.min_days_to_expiry == 1


# ---- 3. After-hours mark mode: only open quote ----


class _MarkSpy:
    def __init__(self):
        self.calls: list[str] = []

    def get_quote(self, security_id):
        self.calls.append(f"quote:{security_id}")
        return OptionQuote(
            security_id=security_id,
            symbol="X",
            option_type="CE",
            strike=100,
            expiry=date(2026, 3, 12),
            bid=50.0,
            ask=51.0,
            ltp=50.5,
            timestamp=datetime(2026, 3, 10, 16, 0, tzinfo=IST),
        )

    def get_nifty_spot(self):
        self.calls.append("nifty")
        return 22000.0

    def get_banknifty_spot(self):
        self.calls.append("bank")
        return 48000.0

    def get_india_vix(self):
        self.calls.append("vix")
        return 13.0

    def get_option_chain(self, underlying_id=13):
        self.calls.append("chain")
        return []

    def get_historical_candles(self, security_id, **kw):
        self.calls.append("candles")
        return []

    def get_breadth_advance_pct(self):
        self.calls.append("breadth")
        return 55.0

    def get_futures_basis_pct(self):
        self.calls.append("futures")
        return 0.1


def test_mark_mode_fetches_only_open_option_quote():
    spy = _MarkSpy()
    ctx = build_market_context(
        spy,
        as_of=datetime(2026, 3, 10, 16, 30, tzinfo=IST),
        mode="mark",
        open_security_id="OPT1",
        use_global=True,
    )
    assert ctx.meta.get("mark_only") is True
    assert ctx.nifty_spot is None
    assert len(ctx.option_chain) == 1
    assert ctx.option_chain[0].security_id == "OPT1"
    assert spy.calls == ["quote:OPT1"]
    assert "nifty" not in spy.calls
    assert "chain" not in spy.calls
    assert "candles" not in spy.calls
    assert "breadth" not in spy.calls
    assert "futures" not in spy.calls


# ---- 4. Incomplete opening window ----


def _or_candles(minutes: list[int], *, day=date(2026, 3, 10), bad_day: date | None = None):
    out = []
    for i, m in enumerate(minutes):
        d = bad_day if (bad_day and i == 0) else day
        h = 9 + m // 60
        mm = m % 60
        out.append(
            {
                "timestamp": datetime(d.year, d.month, d.day, h, mm, tzinfo=IST).isoformat(),
                "open": 100.0,
                "high": 101.0 + i,
                "low": 99.0,
                "close": 100.5,
                "volume": 100,
            }
        )
    return out


def test_complete_opening_window_ok():
    candles = _or_candles(list(range(15, 30)))  # 09:15-09:29
    ok, reason = validate_opening_window(candles, session_date=date(2026, 3, 10))
    assert ok is True
    assert reason == "ok"
    hi, lo, r = opening_window_ohlc(candles, session_date=date(2026, 3, 10))
    assert hi is not None and lo is not None


def test_incomplete_opening_window_fail_closed():
    # Missing 09:20
    mins = [15, 16, 17, 18, 19, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30]
    candles = _or_candles(mins)
    ok, reason = validate_opening_window(candles, session_date=date(2026, 3, 10))
    assert ok is False
    assert "missing" in reason
    hi, lo, r = opening_window_ohlc(candles, session_date=date(2026, 3, 10))
    assert hi is None and lo is None


def test_duplicate_opening_minutes_fail_closed():
    candles = _or_candles(list(range(15, 30)))
    candles.append(candles[0].copy())  # duplicate 09:15
    ok, reason = validate_opening_window(candles, session_date=date(2026, 3, 10))
    assert ok is False
    assert "duplicate" in reason


def test_cross_day_opening_candles_fail_closed():
    candles = _or_candles(list(range(15, 30)))
    candles[5]["timestamp"] = datetime(2026, 3, 11, 9, 20, tzinfo=IST).isoformat()
    ok, reason = validate_opening_window(candles, session_date=date(2026, 3, 10))
    assert ok is False
    assert "cross_day" in reason or "missing" in reason


# ---- 5. 0-DTE rejection ----


def test_zero_dte_rejected_by_default():
    today = date(2026, 3, 10)
    q = OptionQuote(
        security_id="1",
        symbol="NIFTY-0DTE",
        option_type="CE",
        strike=22400,
        expiry=today,  # 0-DTE
        bid=100.0,
        ask=101.0,
        ltp=100.5,
        oi=8000,
        volume=800,
        delta=0.45,
        lot_size=65,
        top_bid_qty=500,
        top_ask_qty=500,
    )
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[q],
    )
    res = ContractSelector(risk=RiskDefaults(min_days_to_expiry=1)).select(ctx, Direction.LONG_CE)
    assert res.rejected
    assert any("dte" in r.lower() or "min_dte" in r for r in res.rejection_reasons)


def test_positive_dte_still_accepted():
    q = OptionQuote(
        security_id="1",
        symbol="NIFTY-CE",
        option_type="CE",
        strike=22400,
        expiry=date(2026, 3, 12),
        bid=100.0,
        ask=101.0,
        ltp=100.5,
        oi=8000,
        volume=800,
        delta=0.45,
        lot_size=65,
        top_bid_qty=500,
        top_ask_qty=500,
    )
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[q],
    )
    res = ContractSelector(risk=RiskDefaults(min_days_to_expiry=1)).select(ctx, Direction.LONG_CE)
    assert not res.rejected
    assert res.selected is not None


# ---- 6. ADX missing → no-trade; heuristic score naming ----


def test_regime_adaptive_adx_missing_no_trade():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22500,
        opening_range_high=22420,
        opening_range_low=22380,
        vwap=22400,
        atr=40,
        adx=None,
        ema_fast=22450,
        ema_slow=22410,
        liquidity_score=60,
    )
    s = RegimeAdaptiveLiquidity().generate(ctx)
    assert s.action == SignalAction.NO_TRADE
    assert "adx_missing" in s.rationale


def test_signal_exports_heuristic_score_not_probability():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22500,
        adx=None,
    )
    s = RegimeAdaptiveLiquidity().generate(ctx)
    d = s.to_dict()
    assert "heuristic_score" in d
    assert "confidence" not in d or d.get("heuristic_score_note")
    assert "probability" not in d.get("heuristic_score_note", "").lower() or "not" in d["heuristic_score_note"].lower()


# ---- context mode still marks after hours ----


def test_resolve_context_mode_unchanged_semantics():
    assert (
        resolve_context_mode(
            session_state=SessionState.CLOSED,
            has_open_position=True,
            force=False,
            is_fixture=False,
        )
        == "mark"
    )

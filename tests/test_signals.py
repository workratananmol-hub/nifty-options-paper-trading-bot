from datetime import datetime
from zoneinfo import ZoneInfo

from src.models.types import Direction, MarketContext, SignalAction
from src.strategies.opening_range import OpeningRangeVwapBreakout
from src.strategies.regime_adaptive import RegimeAdaptiveLiquidity
from src.strategies.vwap_mean_reversion import VwapMeanReversion

IST = ZoneInfo("Asia/Kolkata")


def test_or_breakout_long_ce():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22500,
        opening_range_high=22420,
        opening_range_low=22380,
        vwap=22400,
        atr=40,
        adx=25,
        ema_fast=22450,
        ema_slow=22410,
        breadth_advance_pct=60,
    )
    s = OpeningRangeVwapBreakout().generate(ctx)
    assert s.action == SignalAction.ENTER
    assert s.direction == Direction.LONG_CE


def test_mean_reversion_blocked_in_trend():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22600,
        vwap=22400,
        atr=40,
        adx=30,
    )
    s = VwapMeanReversion().generate(ctx)
    assert s.action == SignalAction.NO_TRADE


def test_event_risk_veto_regime():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22500,
        event_risk=True,
        event_risk_note="RBI",
        opening_range_high=22400,
        opening_range_low=22350,
        vwap=22420,
        atr=30,
    )
    s = RegimeAdaptiveLiquidity().generate(ctx)
    assert s.action == SignalAction.NO_TRADE
    assert "event_risk" in s.rationale

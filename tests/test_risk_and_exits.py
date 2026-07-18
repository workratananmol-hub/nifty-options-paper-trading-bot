from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from src.config import RiskDefaults
from src.engine.risk import RiskManager

IST = ZoneInfo("Asia/Kolkata")


def test_max_entries_and_daily_loss():
    rm = RiskManager(
        RiskDefaults(
            max_entries_per_day=2,
            max_daily_loss_pct=1.0,
            starting_capital=300_000,
            risk_per_trade_pct=1.0,
            max_premium_allocation_pct=8.0,
            stop_loss_pct=25.0,
        )
    )
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    rm.roll_day("2026-03-10")
    # ~1 NIFTY lot: 100 * 65 = 6500 premium notional; stop risk 25% = 1625 < 1%*300k*1.25
    # fee-aware can_enter still passes with large cash buffer
    ok, reason = rm.can_enter(now, premium_per_unit=100, lots=1, lot_size=65)
    assert ok, reason
    rm.state.entries_today = 2
    ok, reason = rm.can_enter(now, 100, 1, 65)
    assert not ok and reason == "max_entries_per_day"
    rm.state.entries_today = 0
    rm.state.day_realized_pnl = -4000  # > 1% of 300k
    ok, reason = rm.can_enter(now, 100, 1, 65)
    assert not ok and reason == "max_daily_loss"


def test_consecutive_loss_cooldown():
    rm = RiskManager(RiskDefaults(consecutive_loss_cooldown=2, cooldown_minutes=30, starting_capital=200_000))
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    rm.on_exit(1000, 10, -100, now)
    rm.on_exit(1000, 10, -100, now)
    assert rm.state.cooldown_until is not None
    ok, reason = rm.can_enter(now + timedelta(minutes=5), 40, 1, 65)
    assert not ok and reason == "consecutive_loss_cooldown"


def test_kill_switch_blocks_entry():
    rm = RiskManager(RiskDefaults(), kill_switch=True)
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    ok, reason = rm.can_enter(now, 40, 1, 65)
    assert not ok and reason == "kill_switch"

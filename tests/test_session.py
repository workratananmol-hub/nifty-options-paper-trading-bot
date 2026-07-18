from datetime import datetime
from zoneinfo import ZoneInfo

from src.market.session import MarketSession, SessionState

IST = ZoneInfo("Asia/Kolkata")


def test_entry_window_and_force_exit():
    ms = MarketSession()
    open_bar = datetime(2026, 3, 10, 9, 20, tzinfo=IST)  # Tue
    assert ms.state(open_bar) == SessionState.OPEN
    assert ms.in_entry_window(open_bar, start_after_open=20, end_before_close=60) is False
    mid = datetime(2026, 3, 10, 10, 30, tzinfo=IST)
    assert ms.in_entry_window(mid, start_after_open=20, end_before_close=60) is True
    late = datetime(2026, 3, 10, 15, 15, tzinfo=IST)
    assert ms.force_exit_due(late, minutes_before_close=20) is True

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.costs import CostModel
from src.engine.fills import FillError, simulate_fill
from src.models.types import OptionQuote
from datetime import date

IST = ZoneInfo("Asia/Kolkata")


def _q(**kwargs):
    base = dict(
        security_id="1",
        symbol="X",
        option_type="CE",
        strike=100,
        expiry=date(2026, 3, 12),
        bid=50.0,
        ask=51.0,
        ltp=50.5,
        top_bid_qty=5000,
        top_ask_qty=5000,
        timestamp=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
    )
    base.update(kwargs)
    return OptionQuote(**base)


def test_buy_at_ask_sell_at_bid_with_slippage():
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    q = _q(timestamp=now)
    cm = CostModel(slippage_bps=10)
    buy = simulate_fill(q, side="BUY", lots=1, lot_size=65, cost_model=cm, now=now)
    sell = simulate_fill(q, side="SELL", lots=1, lot_size=65, cost_model=cm, now=now)
    assert buy.price > 51.0  # ask + slip
    assert sell.price < 50.0  # bid - slip
    assert buy.fees > 0
    assert sell.fees > 0
    assert buy.slippage > 0
    assert sell.slippage > 0


def test_stale_quote_rejected():
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    old = datetime(2026, 3, 10, 9, 0, tzinfo=IST)
    q = _q(timestamp=old)
    with pytest.raises(FillError, match="stale"):
        simulate_fill(
            q,
            side="BUY",
            lots=1,
            lot_size=65,
            cost_model=CostModel(),
            now=now,
            max_quote_age_seconds=60,
        )


def test_missing_quote_rejected():
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    q = _q(bid=None, ask=None, ltp=None, timestamp=now)
    with pytest.raises(FillError):
        simulate_fill(q, side="BUY", lots=1, lot_size=65, cost_model=CostModel(), now=now)

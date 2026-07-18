from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.config import RiskDefaults
from src.models.types import Direction, MarketContext, OptionQuote
from src.strategies.contract_selector import ContractSelector

IST = ZoneInfo("Asia/Kolkata")


def _q(**kwargs) -> OptionQuote:
    base = dict(
        security_id="1",
        symbol="NIFTY-CE",
        option_type="CE",
        strike=22400,
        expiry=date(2026, 3, 12),
        bid=100.0,
        ask=101.0,  # ~1% spread — within 2% default
        ltp=100.5,
        oi=8000,
        volume=800,
        delta=0.45,
        lot_size=65,
        top_bid_qty=500,
        top_ask_qty=500,
    )
    base.update(kwargs)
    return OptionQuote(**base)


def test_selects_liquid_contract():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[_q(), _q(security_id="2", strike=22450, delta=0.38, oi=9000)],
    )
    sel = ContractSelector(risk=RiskDefaults())
    res = sel.select(ctx, Direction.LONG_CE)
    assert not res.rejected
    assert res.selected is not None


def test_rejects_wide_spread():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[_q(bid=100, ask=120)],  # ~18% spread
    )
    res = ContractSelector().select(ctx, Direction.LONG_CE)
    assert res.rejected
    assert any("spread" in r for r in res.rejection_reasons)


def test_rejects_missing_oi_fail_closed():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[_q(oi=None)],
    )
    res = ContractSelector().select(ctx, Direction.LONG_CE)
    assert res.rejected
    assert any("oi" in r for r in res.rejection_reasons)


def test_rejects_missing_bid_ask():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[_q(bid=None, ask=None)],
    )
    res = ContractSelector().select(ctx, Direction.LONG_CE)
    assert res.rejected


def test_rejects_top_book_below_one_lot():
    ctx = MarketContext(
        as_of=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        nifty_spot=22400,
        option_chain=[_q(top_bid_qty=10, top_ask_qty=10, lot_size=65)],
    )
    res = ContractSelector().select(ctx, Direction.LONG_CE)
    assert res.rejected
    assert any("top_book" in r for r in res.rejection_reasons)


def test_default_selector_thresholds():
    d = RiskDefaults()
    assert d.max_spread_pct <= 2.0
    assert d.min_option_oi >= 5000
    assert d.min_option_volume >= 500

"""Regression tests for phase-1 production/runtime defect remediation."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from src.config import RiskDefaults, load_settings
from src.costs import CostModel
from src.data.candles import CandleError, sessionize_candles
from src.data.dhan_adapter import (
    DhanReadOnlyAdapter,
    _parse_option_chain_response,
)
from src.data.market_context import build_market_context, resolve_context_mode
from src.data.security_master import (
    normalize_exchange_segment,
    parse_tick_size,
)
from src.engine.fills import FillError, simulate_fill
from src.engine.journal import PaperJournal
from src.engine.paper_engine import PaperEngine
from src.engine.risk import RiskManager
from src.market.session import SessionState
from src.models.types import OptionQuote, PaperTrade

IST = ZoneInfo("Asia/Kolkata")


# ---- 1. Session candles / multi-day OR-VWAP ----


def test_sessionize_two_day_candles_or_vwap_uses_current_ist_session_only():
    day1 = date(2026, 3, 10)
    day2 = date(2026, 3, 11)
    candles = []
    # Day 1 session: high OR
    for i in range(20):
        m = 15 + i
        candles.append(
            {
                "timestamp": datetime(2026, 3, 10, 9, m, tzinfo=IST).isoformat(),
                "open": 100.0,
                "high": 120.0,
                "low": 99.0,
                "close": 110.0,
                "volume": 1000,
            }
        )
    # Day 2 session: lower range — OR must not bleed day1 highs
    for i in range(20):
        m = 15 + i
        candles.append(
            {
                "timestamp": datetime(2026, 3, 11, 9, m, tzinfo=IST).isoformat(),
                "open": 200.0,
                "high": 205.0,
                "low": 198.0,
                "close": 202.0,
                "volume": 500,
            }
        )
    # Future / still-forming barred
    as_of = datetime(2026, 3, 11, 9, 40, 30, tzinfo=IST)
    candles.append(
        {
            "timestamp": datetime(2026, 3, 11, 9, 41, tzinfo=IST).isoformat(),
            "open": 999,
            "high": 999,
            "low": 999,
            "close": 999,
            "volume": 1,
        }
    )
    sess = sessionize_candles(candles, as_of=as_of)
    assert all("2026-03-11" in c["timestamp"] for c in sess)
    assert all("2026-03-10" not in c["timestamp"] for c in sess)
    highs = [c["high"] for c in sess]
    assert max(highs) <= 205.0
    # forming 09:40 bar excluded (as_of mid-minute with exclude_forming)
    minutes = [c["timestamp"][11:16] for c in sess]
    assert "09:40" not in minutes


def test_sessionize_fail_closed_invalid_timestamp():
    with pytest.raises(CandleError):
        sessionize_candles(
            [{"timestamp": "not-a-date", "open": 1, "high": 1, "low": 1, "close": 1}],
            as_of=datetime(2026, 3, 11, 10, 0, tzinfo=IST),
        )


# ---- 2/3. Dhan batch/throttle/cache + no OI/close sub + CE timestamp ----


class _CountingClient:
    def __init__(self):
        self.quote_calls = 0
        self.option_chain_calls = 0
        self.expiry_calls = 0

    def quote_data(self, payload):
        self.quote_calls += 1
        out = {}
        for seg, ids in payload.items():
            out[seg] = {}
            for sid in ids:
                # LTP only via last_price — close present must not be used as LTP substitute
                out[seg][str(sid)] = {
                    "last_price": 100.0 + int(sid) % 10,
                    "close": 1.0,  # previous close trap
                    "previous_close": 1.0,
                    "oi": 5000,
                    "previous_oi": 999999,  # must not be used
                    "top_bid_price": 10.0,
                    "top_ask_price": 10.2,
                    "top_bid_quantity": 100,
                    "top_ask_quantity": 100,
                }
        return {"data": out}

    def expiry_list(self, under_security_id, under_exchange_segment):
        self.expiry_calls += 1
        exp = (date.today() + timedelta(days=2)).isoformat()
        return {"data": [exp]}

    def option_chain(self, under_security_id, under_exchange_segment, expiry):
        self.option_chain_calls += 1
        return {
            "status": "success",
            "data": {
                "oc": {
                    "22400.000000": {
                        "ce": {
                            "security_id": 50101,
                            "last_price": 180.5,
                            "oi": 12500,
                            # previous_oi must not fill when oi missing — tested separately
                            "volume": 2200,
                            "top_bid_price": 180.0,
                            "top_ask_price": 181.5,
                            "top_bid_quantity": 750,
                            "top_ask_quantity": 680,
                            "implied_volatility": 12.4,
                            "greeks": {"delta": 0.48},
                        },
                        "pe": {
                            "security_id": 50102,
                            "last_price": 160.0,
                            "oi": 11000,
                            "volume": 1800,
                            "top_bid_price": 159.5,
                            "top_ask_price": 160.5,
                            "top_bid_quantity": 600,
                            "top_ask_quantity": 620,
                            "implied_volatility": 13.1,
                            "greeks": {"delta": -0.42},
                        },
                    }
                }
            },
        }

    def intraday_minute_data(self, *a, **k):
        return {"data": []}


def _fake_adapter(client) -> DhanReadOnlyAdapter:
    from src.config import Settings
    from src.data.security_master import SecurityMaster

    settings = Settings(
        trading_mode="paper",
        dhan_client_id="x",
        dhan_access_token="y",
        use_fixtures=False,
    )
    adapter = DhanReadOnlyAdapter.__new__(DhanReadOnlyAdapter)
    adapter.settings = settings
    adapter._client = client
    adapter._master = SecurityMaster([])
    adapter._selected_expiry = None
    from src.data.dhan_adapter import _RateLimiter, QUOTE_MIN_INTERVAL_SEC

    adapter._quote_limiter = _RateLimiter(min_interval=0.0)  # tests control call counts
    adapter._cache = {}
    adapter._cache_ts = {}
    adapter._index_ltp = {}
    adapter._index_ltp_ts = 0.0
    return adapter


def test_batch_index_quotes_single_call_and_no_close_substitution():
    client = _CountingClient()
    adapter = _fake_adapter(client)
    n = adapter.get_nifty_spot()
    b = adapter.get_banknifty_spot()
    v = adapter.get_india_vix()
    assert n is not None and b is not None
    # one batch for all three
    assert client.quote_calls == 1
    # must not return previous_close trap (1.0)
    assert n != 1.0 and b != 1.0


def test_option_chain_ce_quote_has_timezone_aware_timestamp():
    client = _CountingClient()
    adapter = _fake_adapter(client)
    quotes = adapter.get_option_chain()
    ce = next(q for q in quotes if q.option_type == "CE")
    assert ce.timestamp is not None
    assert ce.timestamp.tzinfo is not None
    assert ce.oi == 12500


def test_current_oi_fail_closed_does_not_use_previous_oi():
    exp = date.today() + timedelta(days=2)
    resp = {
        "data": {
            "oc": {
                "22400": {
                    "ce": {
                        "security_id": 9,
                        "previous_oi": 88888,
                        # no oi / open_interest
                        "top_bid_price": 1,
                        "top_ask_price": 2,
                        "last_price": 1.5,
                    }
                }
            }
        }
    }
    quotes = _parse_option_chain_response(resp, fallback_expiry=exp)
    assert len(quotes) == 1
    assert quotes[0].oi is None  # fail closed — previous_oi ignored


def test_option_chain_cache_ttl():
    client = _CountingClient()
    adapter = _fake_adapter(client)
    adapter.get_option_chain()
    adapter.get_option_chain()
    assert client.option_chain_calls == 1


def test_ltp_absent_returns_none_not_close():
    client = _CountingClient()

    def quote_data(payload):
        client.quote_calls += 1
        return {
            "data": {
                "IDX_I": {
                    "13": {"close": 22000.0, "previous_close": 21900.0},
                    "25": {"close": 48000.0},
                    "21": {"close": 12.0},
                }
            }
        }

    client.quote_data = quote_data  # type: ignore
    adapter = _fake_adapter(client)
    assert adapter.get_nifty_spot() is None


# ---- 4. Security master segments / tick ----


def test_normalize_segments_and_tick_size():
    assert normalize_exchange_segment("EQ") == "NSE_EQ"
    assert normalize_exchange_segment("FO", instrument_type="OPTIDX") == "NSE_FNO"
    assert normalize_exchange_segment("INDEX") == "IDX_I"
    assert parse_tick_size("0.05") == 0.05
    assert parse_tick_size("bad") == 0.05
    assert parse_tick_size(None) == 0.05
    # Dhan derivative paise units
    assert parse_tick_size("5.0000", instrument_type="OPTIDX", underlying="NIFTY") == 0.05


# ---- 5. Costs STT 0.15% + GST base ----


def test_cost_stt_sell_015_and_gst_on_expanded_base():
    cm = CostModel(
        brokerage_per_order=20.0,
        stt_sell_pct=0.15,
        exchange_txn_pct=0.03503,
        sebi_turnover_pct=0.0001,
        ipft_pct=0.0005,
        gst_pct=18.0,
        stamp_buy_pct=0.003,
        round_to_paise=False,
    )
    assert cm.stt_sell_pct == 0.15
    price, qty = 100.0, 65
    notional = price * qty
    br = cm.fee_breakdown(price, qty, "SELL")
    assert br["stt"] == pytest.approx(notional * 0.0015)
    taxable = br["brokerage"] + br["exchange"] + br["sebi"] + br["ipft"]
    assert br["gst"] == pytest.approx(taxable * 0.18)
    buy = cm.fee_breakdown(price, qty, "BUY")
    assert buy["stt"] == 0.0
    assert buy["stamp"] > 0


# ---- 6. Fee-aware risk / 100k default / no force lot ----


def test_default_capital_is_100000(monkeypatch):
    assert RiskDefaults().starting_capital == 100_000.0
    monkeypatch.delenv("STARTING_CAPITAL", raising=False)
    monkeypatch.setenv("TRADING_MODE", "paper")
    s = load_settings()
    assert s.risk.starting_capital == 100_000.0


def test_premium_equal_cash_rejected_when_fees_exceed():
    rm = RiskManager(
        RiskDefaults(
            starting_capital=6500.0,
            max_premium_allocation_pct=100.0,
            risk_per_trade_pct=50.0,
            stop_loss_pct=25.0,
        )
    )
    # cash == premium notional; fees push over
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    ok, reason = rm.can_enter(now, premium_per_unit=100.0, lots=1, lot_size=65)
    assert not ok
    assert reason == "insufficient_cash"


def test_size_lots_never_forces_one_when_unaffordable():
    rm = RiskManager(RiskDefaults(starting_capital=10_000.0))
    # one NIFTY lot at 180 * 65 = 11700 > cash
    assert rm.size_lots(180.0, 65) == 0


# ---- 7. Depth total quantity / fill realism ----


def test_fill_rejects_when_total_depth_below_quantity():
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    q = OptionQuote(
        security_id="1",
        symbol="X",
        option_type="CE",
        strike=100,
        expiry=date(2026, 3, 12),
        bid=50.0,
        ask=51.0,
        ltp=50.5,
        top_bid_qty=30,
        top_ask_qty=30,  # less than 65
        timestamp=now,
    )
    with pytest.raises(FillError, match="insufficient_ask_depth"):
        simulate_fill(
            q,
            side="BUY",
            lots=1,
            lot_size=65,
            cost_model=CostModel(),
            now=now,
            require_depth=True,
        )


def test_fill_requires_quote_timestamp():
    now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
    q = OptionQuote(
        security_id="1",
        symbol="X",
        option_type="CE",
        strike=100,
        expiry=date(2026, 3, 12),
        bid=50.0,
        ask=51.0,
        ltp=50.5,
        top_bid_qty=1000,
        top_ask_qty=1000,
        timestamp=None,
    )
    with pytest.raises(FillError, match="missing_quote_timestamp"):
        simulate_fill(
            q,
            side="BUY",
            lots=1,
            lot_size=25,
            cost_model=CostModel(),
            now=now,
            require_depth=True,
        )


# ---- 8. Persistence: zero cash, cooldown, chrono, atomic ----


def test_restart_preserves_zero_cash_and_cooldown(tmp_paths):
    j = PaperJournal(tmp_paths["sqlite"])
    until = datetime(2026, 3, 10, 12, 0, tzinfo=IST)
    j.set_meta(
        "risk_state",
        {
            "version": 2,
            "starting_capital": 10_000.0,
            "cash": 0.0,
            "realized_pnl": -500.0,
            "day_realized_pnl": -500.0,
            "entries_today": 1,
            "consecutive_losses": 2,
            "cooldown_until": until.isoformat(),
            "session_date": "2026-03-10",
            "kill_switch": False,
            "open_positions": 0,
            "notes": ["cooldown_until=..."],
        },
    )
    from src.config import Settings

    s = Settings(trading_mode="paper", use_fixtures=True)
    s.sqlite_path = tmp_paths["sqlite"]
    s.excel_path = tmp_paths["excel"]
    s.csv_path = tmp_paths["csv"]
    s.risk = RiskDefaults(starting_capital=10_000.0)
    eng = PaperEngine(settings=s, source=SimpleNamespace())
    # source needs methods only if run; restore already done
    assert eng.risk.state.cash == 0.0
    assert eng.risk.state.cooldown_until is not None
    assert eng.risk.state.notes


def test_trades_chronological_and_no_silent_overwrite(tmp_paths):
    j = PaperJournal(tmp_paths["sqlite"])

    def _t(tid: str, exit_h: int) -> PaperTrade:
        return PaperTrade(
            trade_id=tid,
            security_id="1",
            symbol="X",
            option_type="CE",
            strike=100,
            expiry="2026-03-12",
            direction="LONG_CE",
            lots=1,
            quantity=25,
            entry_price=10,
            exit_price=12,
            entry_fees=1,
            exit_fees=1,
            slippage_cost=0.1,
            pnl=1,
            pnl_pct=1,
            entry_time=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
            exit_time=datetime(2026, 3, 10, exit_h, 0, tzinfo=IST),
            exit_reason="TARGET",
            strategy="t",
            lot_size=25,
        )

    j.save_trade(_t("P-b", 12))
    j.save_trade(_t("P-a", 11))
    trades = j.list_trades()
    assert [t.trade_id for t in trades] == ["P-a", "P-b"]
    with pytest.raises(ValueError, match="trade_already_exists"):
        j.save_trade(_t("P-a", 13))


def test_close_position_atomic(tmp_paths):
    j = PaperJournal(tmp_paths["sqlite"])
    from src.models.types import PaperPosition

    pos = PaperPosition(
        trade_id="P-atom",
        security_id="1",
        symbol="X",
        option_type="CE",
        strike=100,
        expiry="2026-03-12",
        direction="LONG_CE",
        lots=1,
        quantity=25,
        entry_price=10,
        entry_fees=1,
        entry_time=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        stop_price=8,
        target_price=14,
        trail_peak=10,
        strategy="t",
        lot_size=25,
    )
    j.set_open_position(pos)
    trade = PaperTrade(
        trade_id="P-atom",
        security_id="1",
        symbol="X",
        option_type="CE",
        strike=100,
        expiry="2026-03-12",
        direction="LONG_CE",
        lots=1,
        quantity=25,
        entry_price=10,
        exit_price=12,
        entry_fees=1,
        exit_fees=1,
        slippage_cost=0.2,
        entry_slippage=0.1,
        exit_slippage=0.1,
        pnl=48,
        pnl_pct=19,
        entry_time=pos.entry_time,
        exit_time=datetime(2026, 3, 10, 11, 0, tzinfo=IST),
        exit_reason="TARGET",
        strategy="t",
        lot_size=25,
    )
    j.close_position_atomic(trade, {"cash": 100.0, "version": 2})
    assert j.get_open_position() is None
    assert len(j.list_trades()) == 1
    assert j.get_meta("risk_state")["cash"] == 100.0


# ---- 9/10. Fixture isolation + API gates ----


def test_fixture_isolated_settings_paths():
    from src.config import FIXTURE_LOGS_DIR, fixture_isolated_settings

    s = fixture_isolated_settings()
    assert "fixture" in str(s.sqlite_path).lower() or s.sqlite_path.parent == FIXTURE_LOGS_DIR
    assert s.sqlite_path != load_settings().sqlite_path or "fixture" in str(s.sqlite_path)


def test_api_fixture_disabled_and_csv_path_restricted(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("ENABLE_TEST_ENDPOINTS", "false")
    monkeypatch.setenv("USE_FIXTURES", "true")
    # reload app settings by clearing cache
    from src import api as api_mod
    from fastapi.testclient import TestClient

    api_mod.get_engine.cache_clear()
    # recreate app with current env
    app = api_mod.create_app()
    client = TestClient(app)
    r = client.post("/api/fixture-cycle")
    assert r.status_code == 403
    r2 = client.post("/api/backtest", params={"csv_path": "C:/Windows/win.ini"})
    # Windows resolves this as an out-of-scope path (400/403); POSIX runners
    # cannot resolve the drive path and safely fail earlier as not found (404).
    assert r2.status_code in {400, 401, 403, 404}


def test_api_status_exposes_heartbeat():
    from fastapi.testclient import TestClient
    from src.api import app

    client = TestClient(app)
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert "heartbeat" in body
    assert "data_source" in body["heartbeat"]


# ---- after-hours zero full-context calls ----


class _CallSpySource:
    def __init__(self):
        self.calls = []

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

    def get_security_master(self):
        self.calls.append("master")
        from src.data.security_master import SecurityMaster

        return SecurityMaster([])


def test_closed_market_no_open_position_zero_source_calls(tmp_paths, paper_settings):
    paper_settings.sqlite_path = tmp_paths["sqlite"]
    paper_settings.excel_path = tmp_paths["excel"]
    paper_settings.csv_path = tmp_paths["csv"]
    spy = _CallSpySource()
    eng = PaperEngine(settings=paper_settings, source=spy)
    # Sunday evening closed
    now = datetime(2026, 3, 15, 18, 0, tzinfo=IST)
    out = eng.run_once(now=now, force=False)
    assert out.get("context_mode") == "none"
    assert spy.calls == []
    assert any(a.get("skip") == "market_closed_no_position" for a in out["actions"])


def test_resolve_context_mode_mark_when_open_after_hours():
    assert (
        resolve_context_mode(
            session_state=SessionState.CLOSED,
            has_open_position=True,
            force=False,
            is_fixture=False,
        )
        == "mark"
    )
    assert (
        resolve_context_mode(
            session_state=SessionState.CLOSED,
            has_open_position=False,
            force=False,
            is_fixture=False,
        )
        == "none"
    )

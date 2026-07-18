"""Offline tests for official Dhan v2 option-chain parse + call sequence."""

from __future__ import annotations

from datetime import date, timedelta
from types import ModuleType
from types import SimpleNamespace
import sys
from typing import Any

import pytest

from src.config import NIFTY_UNDERLYING_ID, Settings
from src.data.dhan_adapter import (
    DhanReadOnlyAdapter,
    normalize_expired_options_response,
    normalize_quote_depth,
    _parse_option_chain_response,
)
from src.data.security_master import Instrument, SecurityMaster


def _official_v2_chain_payload(expiry: date) -> dict[str, Any]:
    """Exact-shaped offline fixture matching official data['oc'][strike]['ce'/'pe']."""
    return {
        "status": "success",
        "data": {
            "last_price": 22450.0,
            "oc": {
                "22400.000000": {
                    "ce": {
                        "security_id": 50101,
                        "last_price": 180.5,
                        "oi": 12500,
                        "volume": 2200,
                        "top_bid_price": 180.0,
                        "top_ask_price": 181.5,
                        "top_bid_quantity": 750,
                        "top_ask_quantity": 680,
                        "implied_volatility": 12.4,
                        "greeks": {
                            "delta": 0.48,
                            "gamma": 0.0015,
                            "theta": -9.2,
                            "vega": 7.1,
                        },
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
                        "greeks": {
                            "delta": -0.42,
                            "gamma": 0.0014,
                            "theta": -8.8,
                            "vega": 6.9,
                        },
                    },
                },
                "22450.000000": {
                    "ce": {
                        "security_id": 50103,
                        "last_price": 150.0,
                        "oi": 9000,
                        "volume": 1500,
                        "top_bid_price": 149.5,
                        "top_ask_price": 150.5,
                        "top_bid_quantity": 500,
                        "top_ask_quantity": 510,
                        "implied_volatility": 12.0,
                        "greeks": {"delta": 0.40, "gamma": 0.0016, "theta": -8.0, "vega": 6.5},
                    },
                    "pe": {
                        "security_id": 50104,
                        "last_price": 170.0,
                        "oi": 9500,
                        "volume": 1600,
                        "top_bid_price": 169.5,
                        "top_ask_price": 170.5,
                        "top_bid_quantity": 520,
                        "top_ask_quantity": 530,
                        "implied_volatility": 12.8,
                        "greeks": {"delta": -0.50, "gamma": 0.0015, "theta": -8.5, "vega": 6.7},
                    },
                },
            },
        },
    }


def test_build_client_uses_dhan_context_for_sdk_22(monkeypatch):
    captured: dict[str, Any] = {}

    class FakeContext:
        def __init__(self, client_id, access_token):
            captured["context"] = (client_id, access_token)

    class FakeClient:
        def __init__(self, context):
            captured["client_context"] = context

    module = ModuleType("dhanhq")
    module.DhanContext = FakeContext  # type: ignore[attr-defined]
    module.dhanhq = FakeClient  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "dhanhq", module)

    client = DhanReadOnlyAdapter._build_client("client", "token")
    assert isinstance(client, FakeClient)
    assert captured["context"] == ("client", "token")
    assert captured["client_context"] is not None


def test_parse_official_v2_option_chain_shape():
    expiry = date.today() + timedelta(days=3)
    resp = _official_v2_chain_payload(expiry)
    quotes = _parse_option_chain_response(resp, fallback_expiry=expiry)
    assert len(quotes) == 4
    ce = next(q for q in quotes if q.security_id == "50101")
    assert ce.option_type == "CE"
    assert ce.strike == 22400.0
    assert ce.bid == 180.0
    assert ce.ask == 181.5
    assert ce.top_bid_qty == 750
    assert ce.top_ask_qty == 680
    assert ce.oi == 12500
    assert ce.volume == 2200
    assert ce.iv == 12.4
    assert ce.delta == pytest.approx(0.48)
    assert ce.gamma == pytest.approx(0.0015)
    assert ce.theta == pytest.approx(-9.2)
    assert ce.vega == pytest.approx(7.1)
    assert ce.expiry == expiry

    pe = next(q for q in quotes if q.security_id == "50102")
    assert pe.option_type == "PE"
    assert pe.delta == pytest.approx(-0.42)


def test_option_chain_call_sequence_official_signature():
    """expiry_list -> nearest non-expired -> option_chain(id, 'IDX_I', expiry_iso)."""
    today = date.today()
    e1 = today - timedelta(days=2)  # expired — must be skipped
    e2 = today + timedelta(days=2)
    e3 = today + timedelta(days=9)
    calls: list[tuple] = []

    class FakeClient:
        def expiry_list(self, under_security_id, under_exchange_segment):
            calls.append(("expiry_list", under_security_id, under_exchange_segment))
            return {"data": [e1.isoformat(), e2.isoformat(), e3.isoformat()]}

        def option_chain(self, under_security_id, under_exchange_segment, expiry):
            calls.append(("option_chain", under_security_id, under_exchange_segment, expiry))
            assert under_exchange_segment == "IDX_I"
            assert expiry == e2.isoformat()
            return _official_v2_chain_payload(e2)

    settings = Settings(
        trading_mode="paper",
        dhan_client_id="x",
        dhan_access_token="y",
        use_fixtures=False,
    )
    adapter = DhanReadOnlyAdapter.__new__(DhanReadOnlyAdapter)
    adapter.settings = settings
    adapter._client = FakeClient()
    adapter._master = SecurityMaster(
        [
            Instrument(
                security_id="50101",
                symbol="NIFTY-TEST-22400-CE",
                underlying="NIFTY",
                instrument_type="OPTIDX",
                option_type="CE",
                strike=22400.0,
                expiry=e2,
                lot_size=25,
                exchange_segment="NSE_FNO",
            )
        ]
    )
    adapter._selected_expiry = None

    quotes = adapter.get_option_chain(NIFTY_UNDERLYING_ID)
    assert calls[0][0] == "expiry_list"
    assert calls[0][1] == NIFTY_UNDERLYING_ID
    assert calls[0][2] == "IDX_I"
    assert calls[1][0] == "option_chain"
    assert calls[1][1] == NIFTY_UNDERLYING_ID
    assert calls[1][2] == "IDX_I"
    assert calls[1][3] == e2.isoformat()
    assert adapter._selected_expiry == e2
    assert any(q.security_id == "50101" for q in quotes)
    assert all(q.expiry == e2 for q in quotes)
    enriched = next(q for q in quotes if q.security_id == "50101")
    assert enriched.lot_size == 25


def test_normalize_quote_depth_from_official_fields():
    bid, ask, bq, aq = normalize_quote_depth(
        {
            "top_bid_price": 10.5,
            "top_ask_price": 10.7,
            "top_bid_quantity": 100,
            "top_ask_quantity": 120,
        }
    )
    assert bid == 10.5 and ask == 10.7 and bq == 100 and aq == 120


def test_normalize_quote_depth_from_ladder():
    bid, ask, bq, aq = normalize_quote_depth(
        {
            "depth": {
                "buy": [{"price": 9.0, "quantity": 50}],
                "sell": [{"price": 9.2, "quantity": 40}],
            }
        }
    )
    assert bid == 9.0 and ask == 9.2 and bq == 50 and aq == 40


def test_normalize_expired_options_columnar_ce_pe():
    resp = {
        "data": {
            "ce": {
                "timestamp": ["2026-01-02T09:15:00", "2026-01-02T09:16:00"],
                "open": [100.0, 101.0],
                "high": [102.0, 103.0],
                "low": [99.0, 100.0],
                "close": [101.0, 102.0],
                "volume": [500, 600],
                "oi": [10000, 10100],
                "iv": [12.0, 12.1],
            },
            "pe": {
                "timestamp": ["2026-01-02T09:15:00"],
                "open": [80.0],
                "high": [81.0],
                "low": [79.0],
                "close": [80.5],
                "volume": [400],
                "oi": [9000],
                "iv": [13.0],
            },
        }
    }
    rows = normalize_expired_options_response(resp)
    assert len(rows) == 3
    ce_rows = [r for r in rows if r["side"] == "CE"]
    pe_rows = [r for r in rows if r["side"] == "PE"]
    assert len(ce_rows) == 2
    assert len(pe_rows) == 1
    assert ce_rows[0]["timestamp"] == "2026-01-02T09:15:00"
    assert ce_rows[0]["close"] == 101.0
    assert ce_rows[0]["oi"] == 10000
    assert pe_rows[0]["close"] == 80.5


def test_breadth_and_basis_fail_closed_on_empty_master():
    from src.data.security_master import SecurityMaster

    settings = Settings(
        trading_mode="paper",
        dhan_client_id="x",
        dhan_access_token="y",
        use_fixtures=False,
    )
    adapter = DhanReadOnlyAdapter.__new__(DhanReadOnlyAdapter)
    adapter.settings = settings
    adapter._client = SimpleNamespace()
    adapter._master = SecurityMaster([])
    adapter._selected_expiry = None

    assert adapter.get_breadth_advance_pct() is None
    assert adapter.get_futures_basis_pct() is None
    assert adapter.get_nearest_nifty_futidx() is None

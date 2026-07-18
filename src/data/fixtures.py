"""Deterministic fixture/replay market data for offline tests and demos."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.config import BANKNIFTY_UNDERLYING_ID, FIXTURES_DIR, NIFTY_UNDERLYING_ID
from src.data.security_master import Instrument, SecurityMaster
from src.models.types import OptionQuote

IST = ZoneInfo("Asia/Kolkata")


def _fixture_session_day() -> date:
    # Fixed research session date for determinism
    return date(2026, 3, 10)


def _dt(hour: int, minute: int, second: int = 0) -> datetime:
    d = _fixture_session_day()
    return datetime(d.year, d.month, d.day, hour, minute, second, tzinfo=IST)


def default_fixture_payload() -> dict[str, Any]:
    """Build a complete deterministic session: OR, breakout, option move, exit."""
    expiry = date(2026, 3, 12)
    lot = 65  # fixture-resolved lot (not a live hardcode path for production master)
    nifty_open = 22_400.0
    candles: list[dict[str, Any]] = []
    # 09:15-09:34 opening range ~ flat then slight drift
    price = nifty_open
    for i in range(20):
        h = 9
        m = 15 + i
        if m >= 60:
            h = 10
            m -= 60
        high = price + 8
        low = price - 6
        close = price + (1.5 if i % 2 == 0 else -0.5)
        candles.append(
            {
                "timestamp": _dt(h, m).isoformat(),
                "open": price,
                "high": high,
                "low": low,
                "close": close,
                "volume": 1000 + i * 10,
            }
        )
        price = close
    or_high = max(c["high"] for c in candles[:15])
    # breakout sequence 09:35 onward
    for i in range(40):
        total_min = 35 + i
        h = 9 + total_min // 60
        m = total_min % 60
        if i < 8:
            close = or_high + 12 + i * 3
        elif i < 20:
            close = or_high + 40 + (i - 8) * 1.5
        else:
            close = or_high + 55 - (i - 20) * 0.5
        candles.append(
            {
                "timestamp": _dt(h, m).isoformat(),
                "open": price,
                "high": max(price, close) + 5,
                "low": min(price, close) - 4,
                "close": close,
                "volume": 1500 + i * 20,
            }
        )
        price = close

    spot = candles[-1]["close"]
    atm = round(spot / 50) * 50
    chain: list[dict[str, Any]] = []
    for k in range(-5, 6):
        strike = atm + k * 50
        # CE richer OI above, PE below
        ce_oi = 8000 - abs(k) * 400 + (500 if k >= 0 else 0)
        pe_oi = 7500 - abs(k) * 350 + (500 if k <= 0 else 0)
        ce_delta = max(0.05, min(0.95, 0.5 - k * 0.07))
        pe_delta = -max(0.05, min(0.95, 0.5 + k * 0.07))
        # liquid 0.35-0.60 delta CE around k=-1,0; spread ~0.8% (<=2% default)
        ce_bid = max(20.0, 180 - abs(k) * 25 + 10)
        ce_ask = ce_bid + 1.5
        pe_bid = max(20.0, 170 - abs(k) * 25 + 8)
        pe_ask = pe_bid + 1.5
        # Strict liquidity defaults: OI>=5000, volume>=500, top book >= 1 lot
        ce_oi = max(ce_oi, 5_500)
        pe_oi = max(pe_oi, 5_500)
        ce_vol = 800 + (200 if abs(k) <= 1 else 50)
        pe_vol = 750 + (180 if abs(k) <= 1 else 40)
        chain.append(
            {
                "security_id": f"FCE{int(strike)}",
                "symbol": f"NIFTY{expiry.strftime('%d%b%y').upper()}{int(strike)}CE",
                "option_type": "CE",
                "strike": strike,
                "expiry": expiry.isoformat(),
                "bid": ce_bid,
                "ask": ce_ask,
                "ltp": (ce_bid + ce_ask) / 2,
                "oi": ce_oi,
                "volume": ce_vol,
                "iv": 12.5 + abs(k) * 0.4,
                "delta": ce_delta,
                "gamma": 0.0012,
                "theta": -8.5,
                "vega": 6.2,
                "lot_size": lot,
                "top_bid_qty": max(1200, lot * 10),
                "top_ask_qty": max(1100, lot * 10),
            }
        )
        chain.append(
            {
                "security_id": f"FPE{int(strike)}",
                "symbol": f"NIFTY{expiry.strftime('%d%b%y').upper()}{int(strike)}PE",
                "option_type": "PE",
                "strike": strike,
                "expiry": expiry.isoformat(),
                "bid": pe_bid,
                "ask": pe_ask,
                "ltp": (pe_bid + pe_ask) / 2,
                "oi": pe_oi,
                "volume": pe_vol,
                "iv": 13.0 + abs(k) * 0.5,
                "delta": pe_delta,
                "gamma": 0.0011,
                "theta": -8.0,
                "vega": 6.0,
                "lot_size": lot,
                "top_bid_qty": max(1000, lot * 10),
                "top_ask_qty": max(1000, lot * 10),
            }
        )

    # Premium path for selected CE (ATM) used by paper engine in fixture cycle.
    # Target default is +35% of entry premium — path must clear that via normal exit.
    atm_ce = next(x for x in chain if x["option_type"] == "CE" and x["strike"] == atm)
    base_bid = float(atm_ce["bid"])
    base_ask = float(atm_ce["ask"])
    base_ltp = float(atm_ce["ltp"])
    premium_path = [
        {"ts": _dt(9, 40).isoformat(), "bid": base_bid, "ask": base_ask, "ltp": base_ltp},
        {"ts": _dt(10, 0).isoformat(), "bid": base_bid + 20, "ask": base_ask + 20, "ltp": base_ltp + 20},
        {"ts": _dt(10, 30).isoformat(), "bid": base_bid + 50, "ask": base_ask + 50, "ltp": base_ltp + 50},
        {"ts": _dt(11, 0).isoformat(), "bid": base_bid + 80, "ask": base_ask + 80, "ltp": base_ltp + 80},
        {"ts": _dt(14, 0).isoformat(), "bid": base_bid + 65, "ask": base_ask + 65, "ltp": base_ltp + 65},
        {"ts": _dt(15, 5).isoformat(), "bid": base_bid + 45, "ask": base_ask + 45, "ltp": base_ltp + 45},
    ]

    return {
        "session_date": _fixture_session_day().isoformat(),
        "nifty_spot": spot,
        "banknifty_spot": 48_250.0,
        "india_vix": 13.2,
        "breadth_advance_pct": 62.0,
        "futures_basis_pct": 0.12,
        "event_risk": False,
        "event_risk_note": "",
        "candles": candles,
        "option_chain": chain,
        "premium_path": premium_path,
        "global_context": {
            "USDINR": 83.1,
            "CRUDE": 78.5,
            "GOLD": 2320.0,
            "SPX": 5200.0,
            "NASDAQ": 16400.0,
            "DOW": 39000.0,
            "NIKKEI": 38000.0,
            "HANG_SENG": 17000.0,
            "US_VIX": 14.5,
            "NIFTY_PROXY": spot,
            "BANKNIFTY_PROXY": 48250.0,
        },
        "constituent_moves": {"up": 31, "down": 19},
        "lot_size": lot,
        "expiry": expiry.isoformat(),
    }


def ensure_fixture_files() -> Path:
    """Write deterministic offline fixtures (always refresh session payload for criteria)."""
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    path = FIXTURES_DIR / "session.json"
    path.write_text(json.dumps(default_fixture_payload(), indent=2), encoding="utf-8")
    symbols = FIXTURES_DIR / "nifty50_symbols.json"
    if not symbols.exists():
        from src.data.constituents import BUNDLED_NIFTY50

        symbols.write_text(json.dumps({"symbols": BUNDLED_NIFTY50}, indent=2), encoding="utf-8")
    return path


class FixtureMarketData:
    """Replay fixed session data. Fully offline."""

    def __init__(self, path: Path | None = None, payload: dict[str, Any] | None = None):
        if payload is not None:
            self.payload = payload
        else:
            ensure_fixture_files()
            p = path or (FIXTURES_DIR / "session.json")
            self.payload = json.loads(p.read_text(encoding="utf-8"))
        self._premium_idx = 0
        self._clock = _dt(9, 40)

    def set_clock(self, when: datetime) -> None:
        self._clock = when

    def advance_premium(self) -> dict[str, Any] | None:
        path = self.payload.get("premium_path") or []
        if self._premium_idx >= len(path):
            return path[-1] if path else None
        row = path[self._premium_idx]
        self._premium_idx += 1
        return row

    def get_security_master(self) -> SecurityMaster:
        expiry = date.fromisoformat(self.payload["expiry"])
        lot = int(self.payload.get("lot_size") or 65)
        instruments: list[Instrument] = []
        for row in self.payload.get("option_chain") or []:
            instruments.append(
                Instrument(
                    security_id=str(row["security_id"]),
                    symbol=str(row["symbol"]),
                    underlying="NIFTY",
                    instrument_type="OPTIDX",
                    option_type=str(row["option_type"]),
                    strike=float(row["strike"]),
                    expiry=expiry,
                    lot_size=int(row.get("lot_size") or lot),
                )
            )
        instruments.append(
            Instrument(
                security_id=str(NIFTY_UNDERLYING_ID),
                symbol="NIFTY",
                underlying="NIFTY",
                instrument_type="INDEX",
                option_type=None,
                strike=None,
                expiry=None,
                lot_size=0,
                exchange_segment="IDX_I",
            )
        )
        return SecurityMaster(instruments)

    def get_nifty_spot(self) -> float | None:
        return float(self.payload["nifty_spot"])

    def get_banknifty_spot(self) -> float | None:
        return float(self.payload.get("banknifty_spot") or 0) or None

    def get_india_vix(self) -> float | None:
        v = self.payload.get("india_vix")
        return float(v) if v is not None else None

    def get_option_chain(self, underlying_id: int = NIFTY_UNDERLYING_ID) -> list[OptionQuote]:
        _ = underlying_id
        quotes: list[OptionQuote] = []
        for row in self.payload.get("option_chain") or []:
            quotes.append(self._row_to_quote(row))
        # Overlay current premium path on ATM CE and PE so fixture exits work
        # for either direction (regime_adaptive may select CE breakout or PE fade).
        path = self.payload.get("premium_path") or []
        if path:
            idx = min(max(self._premium_idx - 1, 0), len(path) - 1)
            prem = path[idx]
            spot = float(self.payload["nifty_spot"])
            atm = round(spot / 50) * 50
            for q in quotes:
                if abs(q.strike - atm) < 1e-6 and q.option_type in {"CE", "PE"}:
                    q.bid = float(prem["bid"])
                    q.ask = float(prem["ask"])
                    q.ltp = float(prem["ltp"])
        return quotes

    def get_quote(self, security_id: str) -> OptionQuote | None:
        for q in self.get_option_chain():
            if q.security_id == str(security_id):
                return q
        return None

    def get_historical_candles(
        self,
        security_id: str,
        *,
        interval_minutes: int = 1,
        days: int = 5,
    ) -> list[dict[str, Any]]:
        _ = security_id, interval_minutes, days
        return list(self.payload.get("candles") or [])

    def _row_to_quote(self, row: dict[str, Any]) -> OptionQuote:
        exp = row.get("expiry")
        expiry = date.fromisoformat(exp) if isinstance(exp, str) else _fixture_session_day() + timedelta(days=2)
        return OptionQuote(
            security_id=str(row["security_id"]),
            symbol=str(row["symbol"]),
            option_type=str(row["option_type"]).upper(),
            strike=float(row["strike"]),
            expiry=expiry,
            bid=float(row["bid"]) if row.get("bid") is not None else None,
            ask=float(row["ask"]) if row.get("ask") is not None else None,
            ltp=float(row["ltp"]) if row.get("ltp") is not None else None,
            oi=int(row["oi"]) if row.get("oi") is not None else None,
            volume=int(row["volume"]) if row.get("volume") is not None else None,
            iv=float(row["iv"]) if row.get("iv") is not None else None,
            delta=float(row["delta"]) if row.get("delta") is not None else None,
            gamma=float(row["gamma"]) if row.get("gamma") is not None else None,
            theta=float(row["theta"]) if row.get("theta") is not None else None,
            vega=float(row["vega"]) if row.get("vega") is not None else None,
            lot_size=int(row["lot_size"]) if row.get("lot_size") is not None else None,
            top_bid_qty=int(row["top_bid_qty"]) if row.get("top_bid_qty") is not None else None,
            top_ask_qty=int(row["top_ask_qty"]) if row.get("top_ask_qty") is not None else None,
            timestamp=self._clock,
        )

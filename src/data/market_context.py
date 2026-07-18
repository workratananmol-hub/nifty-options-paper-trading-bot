"""Build MarketContext snapshots from a MarketDataSource.

Sessionizes intraday candles in Asia/Kolkata so OR/VWAP reset each session.
Supports after-hours minimal fetch when an open paper position needs marking.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.data.candles import (
    CandleError,
    opening_window_ohlc,
    session_ohlcv_arrays,
    sessionize_candles,
)
from src.data.global_context import fetch_global_context, global_context_from_dict
from src.indicators import adx, atr, ema, vwap
from src.market.session import MarketSession, SessionState
from src.models.types import MarketContext, OptionQuote

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


def _series(candles: list[dict[str, Any]], key: str) -> list[float]:
    return [float(c[key]) for c in candles if c.get(key) is not None]


def compute_chain_metrics(chain: list[OptionQuote], spot: float | None) -> dict[str, float | None]:
    call_oi = sum((q.oi or 0) for q in chain if q.option_type == "CE")
    put_oi = sum((q.oi or 0) for q in chain if q.option_type == "PE")
    pcr = (put_oi / call_oi) if call_oi > 0 else None

    call_wall = None
    put_wall = None
    if chain:
        ces = [q for q in chain if q.option_type == "CE" and q.oi]
        pes = [q for q in chain if q.option_type == "PE" and q.oi]
        if ces:
            call_wall = max(ces, key=lambda q: q.oi or 0).strike
        if pes:
            put_wall = max(pes, key=lambda q: q.oi or 0).strike

    atm_iv = None
    iv_skew = None
    if spot is not None and chain:
        atm = min(chain, key=lambda q: abs(q.strike - spot))
        atm_iv = atm.iv
        otm_put = [q for q in chain if q.option_type == "PE" and q.strike < spot and q.iv is not None]
        otm_call = [q for q in chain if q.option_type == "CE" and q.strike > spot and q.iv is not None]
        if otm_put and otm_call:
            put_iv = min(otm_put, key=lambda q: abs(q.strike - (spot - 100))).iv
            call_iv = min(otm_call, key=lambda q: abs(q.strike - (spot + 100))).iv
            if put_iv is not None and call_iv is not None:
                iv_skew = put_iv - call_iv

    spreads = [q.spread_pct for q in chain if q.spread_pct is not None]
    ois = [q.oi for q in chain if q.oi]
    spread_score = 50.0
    if spreads:
        med = sorted(spreads)[len(spreads) // 2]
        spread_score = max(0.0, min(100.0, 100.0 - med * 8))
    oi_score = 50.0
    if ois:
        med_oi = sorted(ois)[len(ois) // 2]
        oi_score = max(0.0, min(100.0, med_oi / 100.0))
    liquidity = spread_score * 0.6 + oi_score * 0.4

    return {
        "pcr_oi": pcr,
        "call_oi_wall": call_wall,
        "put_oi_wall": put_wall,
        "atm_iv": atm_iv,
        "iv_skew": iv_skew,
        "liquidity_score": liquidity,
    }


def build_market_context(
    source: Any,
    *,
    as_of: datetime | None = None,
    use_global: bool = False,
    event_risk: bool | None = None,
    event_risk_note: str = "",
    mode: str = "full",
    open_security_id: str | None = None,
) -> MarketContext:
    """Build context.

    mode:
      - ``full``: normal session snapshot (may still be skipped by source after-hours)
      - ``mark``: only what is required to mark/force-close an open position
      - ``none``: empty context (no market-data calls expected from engine when flat after-hours)
    """
    as_of = as_of or datetime.now(IST)
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=IST)

    data_quality: dict[str, Any] = {"mode": mode, "errors": []}

    if mode == "none":
        return MarketContext(
            as_of=as_of,
            nifty_spot=None,
            meta={"data_quality": data_quality, "skipped": "no_fetch"},
        )

    if mode == "mark":
        # Minimal: only the open option quote needed to mark/close. No spot,
        # candles, breadth, futures, global data, or full chain.
        chain: list[OptionQuote] = []
        q = None
        if open_security_id and hasattr(source, "get_quote"):
            try:
                q = source.get_quote(open_security_id)
            except Exception as exc:  # noqa: BLE001
                data_quality["errors"].append(f"mark_quote:{exc}")
        if q is not None:
            chain = [q]
        return MarketContext(
            as_of=as_of,
            nifty_spot=None,
            option_chain=chain,
            meta={"data_quality": data_quality, "mark_only": True},
        )

    # Full path
    nifty = source.get_nifty_spot()
    bank = source.get_banknifty_spot()
    vix = source.get_india_vix()
    chain = source.get_option_chain()
    raw_candles = source.get_historical_candles(str(13))

    session_candles: list[dict[str, Any]] = []
    try:
        session_candles = sessionize_candles(raw_candles or [], as_of=as_of)
    except CandleError as exc:
        data_quality["errors"].append(f"candle_sessionize:{exc}")
        session_candles = []
        # Fail closed for OR/VWAP when timestamps invalid
        logger.info("candle sessionize failed closed: %s", exc)

    _opens, highs, lows, closes, volumes = session_ohlcv_arrays(session_candles)
    if not volumes and closes:
        volumes = [1.0] * len(closes)

    # OR requires a complete single-session opening window — never substitute later bars
    or_h, or_l, or_reason = opening_window_ohlc(
        session_candles, bars=15, session_date=as_of.date()
    )
    data_quality["opening_window"] = or_reason
    if or_h is None:
        data_quality["errors"].append(f"opening_window:{or_reason}")

    # VWAP/indicators use only current IST session bars (daily reset by sessionize)
    vwap_s = vwap(highs, lows, closes, volumes) if closes else []
    ema_f = ema(closes, 9) if closes else []
    ema_s = ema(closes, 21) if closes else []
    atr_s = atr(highs, lows, closes, 14) if closes else []
    adx_s = adx(highs, lows, closes, 14) if closes else []

    metrics = compute_chain_metrics(chain, nifty)

    breadth: float | None = None
    futures_basis: float | None = None
    gctx: dict[str, float | None]

    payload = getattr(source, "payload", None)
    if isinstance(payload, dict):
        if payload.get("breadth_advance_pct") is not None:
            breadth = float(payload["breadth_advance_pct"])
        if payload.get("futures_basis_pct") is not None:
            futures_basis = float(payload["futures_basis_pct"])
        if event_risk is None:
            event_risk = bool(payload.get("event_risk", False))
            if not event_risk_note:
                event_risk_note = str(payload.get("event_risk_note") or "")
        gctx = global_context_from_dict(payload.get("global_context"))
    else:
        breadth_fn = getattr(source, "get_breadth_advance_pct", None)
        if callable(breadth_fn):
            try:
                breadth = breadth_fn()
            except Exception:  # noqa: BLE001
                breadth = None
        basis_fn = getattr(source, "get_futures_basis_pct", None)
        if callable(basis_fn):
            try:
                futures_basis = basis_fn()
            except Exception:  # noqa: BLE001
                futures_basis = None
        gctx = fetch_global_context(enabled=use_global)

    if event_risk is None:
        event_risk = False

    sess = MarketSession()
    data_quality["session_state"] = sess.state(as_of).value
    data_quality["session_candle_count"] = len(session_candles)
    data_quality["raw_candle_count"] = len(raw_candles or [])

    return MarketContext(
        as_of=as_of,
        nifty_spot=nifty,
        banknifty_spot=bank,
        india_vix=vix,
        breadth_advance_pct=breadth,
        futures_basis_pct=futures_basis,
        pcr_oi=metrics["pcr_oi"],
        call_oi_wall=metrics["call_oi_wall"],
        put_oi_wall=metrics["put_oi_wall"],
        atm_iv=metrics["atm_iv"],
        iv_skew=metrics["iv_skew"],
        liquidity_score=metrics["liquidity_score"],
        event_risk=bool(event_risk),
        event_risk_note=event_risk_note,
        opening_range_high=or_h,
        opening_range_low=or_l,
        vwap=vwap_s[-1] if vwap_s and vwap_s[-1] is not None else None,
        ema_fast=ema_f[-1] if ema_f and ema_f[-1] is not None else None,
        ema_slow=ema_s[-1] if ema_s and ema_s[-1] is not None else None,
        atr=atr_s[-1] if atr_s and atr_s[-1] is not None else None,
        adx=adx_s[-1] if adx_s and adx_s[-1] is not None else None,
        global_context=gctx,
        option_chain=chain,
        candles=session_candles,
        meta={
            "candle_count": len(session_candles),
            "chain_count": len(chain),
            "use_global": use_global,
            "data_quality": data_quality,
        },
    )


def resolve_context_mode(
    *,
    session_state: SessionState,
    has_open_position: bool,
    force: bool = False,
    is_fixture: bool = False,
) -> str:
    """Decide whether to fetch full context, mark-only, or nothing."""
    if is_fixture or force:
        return "full"
    if session_state == SessionState.OPEN:
        return "full"
    if has_open_position:
        return "mark"
    return "none"

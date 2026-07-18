"""Domain types for paper options research system."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any


class Direction(str, Enum):
    LONG_CE = "LONG_CE"
    LONG_PE = "LONG_PE"
    FLAT = "FLAT"


class SignalAction(str, Enum):
    ENTER = "ENTER"
    EXIT = "EXIT"
    HOLD = "HOLD"
    NO_TRADE = "NO_TRADE"


class ExitReason(str, Enum):
    STOP = "STOP"
    TARGET = "TARGET"
    TRAIL = "TRAIL"
    TIME = "TIME"
    SIGNAL = "SIGNAL"
    KILL_SWITCH = "KILL_SWITCH"
    SESSION_END = "SESSION_END"
    RISK = "RISK"


@dataclass
class OptionQuote:
    security_id: str
    symbol: str
    option_type: str  # CE / PE
    strike: float
    expiry: date
    bid: float | None
    ask: float | None
    ltp: float | None
    oi: int | None = None
    volume: int | None = None
    iv: float | None = None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    lot_size: int | None = None
    top_bid_qty: int | None = None
    top_ask_qty: int | None = None
    timestamp: datetime | None = None

    @property
    def mid(self) -> float | None:
        if self.bid is not None and self.ask is not None and self.bid > 0 and self.ask > 0:
            return (self.bid + self.ask) / 2.0
        return self.ltp

    @property
    def spread_pct(self) -> float | None:
        if self.bid is None or self.ask is None or self.bid <= 0 or self.ask <= 0:
            return None
        mid = (self.bid + self.ask) / 2.0
        if mid <= 0:
            return None
        return ((self.ask - self.bid) / mid) * 100.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if self.expiry:
            d["expiry"] = self.expiry.isoformat()
        if self.timestamp:
            d["timestamp"] = self.timestamp.isoformat()
        return d


@dataclass
class ContractCandidate:
    quote: OptionQuote
    score: float
    accepted: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "quote": self.quote.to_dict(),
            "score": self.score,
            "accepted": self.accepted,
            "reasons": list(self.reasons),
        }


@dataclass
class MarketContext:
    as_of: datetime
    nifty_spot: float | None
    banknifty_spot: float | None = None
    india_vix: float | None = None
    breadth_advance_pct: float | None = None
    futures_basis_pct: float | None = None
    pcr_oi: float | None = None
    call_oi_wall: float | None = None
    put_oi_wall: float | None = None
    atm_iv: float | None = None
    iv_skew: float | None = None
    liquidity_score: float | None = None
    event_risk: bool = False
    event_risk_note: str = ""
    opening_range_high: float | None = None
    opening_range_low: float | None = None
    vwap: float | None = None
    ema_fast: float | None = None
    ema_slow: float | None = None
    atr: float | None = None
    adx: float | None = None
    global_context: dict[str, float | None] = field(default_factory=dict)
    option_chain: list[OptionQuote] = field(default_factory=list)
    candles: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "nifty_spot": self.nifty_spot,
            "banknifty_spot": self.banknifty_spot,
            "india_vix": self.india_vix,
            "breadth_advance_pct": self.breadth_advance_pct,
            "futures_basis_pct": self.futures_basis_pct,
            "pcr_oi": self.pcr_oi,
            "call_oi_wall": self.call_oi_wall,
            "put_oi_wall": self.put_oi_wall,
            "atm_iv": self.atm_iv,
            "iv_skew": self.iv_skew,
            "liquidity_score": self.liquidity_score,
            "event_risk": self.event_risk,
            "event_risk_note": self.event_risk_note,
            "opening_range_high": self.opening_range_high,
            "opening_range_low": self.opening_range_low,
            "vwap": self.vwap,
            "ema_fast": self.ema_fast,
            "ema_slow": self.ema_slow,
            "atr": self.atr,
            "adx": self.adx,
            "global_context": self.global_context,
            "option_chain_count": len(self.option_chain),
            "meta": self.meta,
        }


@dataclass
class Signal:
    action: SignalAction
    direction: Direction
    heuristic_score: float  # uncalibrated research score — NOT a probability or AI confidence
    strategy: str
    rationale: str
    timestamp: datetime
    target_premium_move_pct: float | None = None
    stop_premium_move_pct: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def confidence(self) -> float:
        """Backward-compat alias for heuristic_score (not a calibrated probability)."""
        return self.heuristic_score

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "direction": self.direction.value,
            "heuristic_score": self.heuristic_score,
            "heuristic_score_note": "uncalibrated research score; not a probability or AI confidence",
            "strategy": self.strategy,
            "rationale": self.rationale,
            "timestamp": self.timestamp.isoformat(),
            "target_premium_move_pct": self.target_premium_move_pct,
            "stop_premium_move_pct": self.stop_premium_move_pct,
            "metadata": self.metadata,
        }


@dataclass
class StrategyResult:
    signal: Signal
    candidates: list[ContractCandidate] = field(default_factory=list)
    selected: ContractCandidate | None = None
    rejected: bool = False
    rejection_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal": self.signal.to_dict(),
            "selected": self.selected.to_dict() if self.selected else None,
            "rejected": self.rejected,
            "rejection_reasons": list(self.rejection_reasons),
            "candidates": [c.to_dict() for c in self.candidates[:10]],
        }


@dataclass
class Fill:
    side: str  # BUY / SELL
    price: float
    quantity: int  # lots * lot_size
    lots: int
    slippage: float
    fees: float
    timestamp: datetime
    security_id: str
    symbol: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["timestamp"] = self.timestamp.isoformat()
        return d


@dataclass
class PaperPosition:
    trade_id: str
    security_id: str
    symbol: str
    option_type: str
    strike: float
    expiry: str
    direction: str
    lots: int
    quantity: int
    entry_price: float
    entry_fees: float
    entry_time: datetime
    stop_price: float
    target_price: float
    trail_peak: float
    strategy: str
    lot_size: int
    status: str = "OPEN"
    unrealized_pnl: float = 0.0
    entry_slippage: float = 0.0
    tick_size: float = 0.05

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["entry_time"] = self.entry_time.isoformat()
        return d


@dataclass
class PaperTrade:
    trade_id: str
    security_id: str
    symbol: str
    option_type: str
    strike: float
    expiry: str
    direction: str
    lots: int
    quantity: int
    entry_price: float
    exit_price: float
    entry_fees: float
    exit_fees: float
    slippage_cost: float  # entry + exit slippage INR
    pnl: float
    pnl_pct: float
    entry_time: datetime
    exit_time: datetime
    exit_reason: str
    strategy: str
    lot_size: int
    mode: str = "paper"
    entry_slippage: float = 0.0
    exit_slippage: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["entry_time"] = self.entry_time.isoformat()
        d["exit_time"] = self.exit_time.isoformat()
        return d

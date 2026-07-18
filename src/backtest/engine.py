"""Evidence-safe options backtest with direction-specific quotes.

Data contract (required columns):
  timestamp, open, high, low, close, volume,
  ce_bid, ce_ask, pe_bid, pe_ask,
  ce_security_id, pe_security_id,
  ce_expiry, pe_expiry, ce_strike, pe_strike,
  ce_quote_timestamp, pe_quote_timestamp,
  quantity OR lot_size

Never substitutes spot close for option premium. Never fabricates spreads.
Signals use bars through i only; entries at bar i+1 ask; exits at bid + costs.
Session-local indicators; no overnight holds; force-close before session end.
Capital/risk: sequential cash from starting_capital; skip unaffordable entries.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Sequence
from zoneinfo import ZoneInfo

import pandas as pd

from src.backtest.metrics import (
    DEFAULT_MIN_HOLDOUT_DAYS,
    DEFAULT_MIN_OOS_DAYS,
    Metrics,
    compute_metrics,
    provisional_leader_eligible,
    sufficient_for_winner,
)
from src.costs import CostModel
from src.config import RiskDefaults
from src.market.session import (
    MARKET_CLOSE,
    MARKET_OPEN,
    calendar_status,
    is_nse_holiday,
)

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = MARKET_OPEN
SESSION_CLOSE = MARKET_CLOSE

# Live RiskDefaults minute windows (09:35 entry open, 14:30 entry cut-off, 15:10 force exit)
_DEFAULT_ENTRY_START_AFTER_OPEN = RiskDefaults.entry_start_minutes_after_open
_DEFAULT_ENTRY_END_BEFORE_CLOSE = RiskDefaults.entry_end_minutes_before_close
_DEFAULT_TIME_EXIT_BEFORE_CLOSE = RiskDefaults.time_exit_minutes_before_close

REQUIRED_SPOT = {"timestamp", "open", "high", "low", "close", "volume"}
REQUIRED_QUOTES = {"ce_bid", "ce_ask", "pe_bid", "pe_ask"}
REQUIRED_CONTRACT = {
    "ce_security_id",
    "pe_security_id",
    "ce_expiry",
    "pe_expiry",
    "ce_strike",
    "pe_strike",
    "ce_quote_timestamp",
    "pe_quote_timestamp",
}
QTY_COLS = ("quantity", "lot_size", "qty")

# Default max quote age vs bar timestamp (seconds)
DEFAULT_MAX_QUOTE_AGE_SECONDS = 60

BACKTEST_SCHEMA_HELP = (
    "Required CSV columns: timestamp, open, high, low, close, volume, "
    "ce_bid, ce_ask, pe_bid, pe_ask, "
    "ce_security_id, pe_security_id, ce_expiry, pe_expiry, ce_strike, pe_strike, "
    "ce_quote_timestamp, pe_quote_timestamp, "
    "and quantity (or lot_size). "
    "Quotes must be executable option premiums (not spot). "
    "Timestamps must be strictly increasing weekday NSE regular-session minutes. "
    "Synthetic smoke runs are labelled and never declare a winner."
)


class BacktestDataError(ValueError):
    """Raised when evaluation data violates the options backtest contract."""


@dataclass
class BacktestTrade:
    entry_idx: int
    exit_idx: int
    direction: str
    entry_price: float
    exit_price: float
    pnl: float
    reason: str
    quantity: int = 0
    session_date: str = ""
    entry_time: str = ""
    exit_time: str = ""
    rejected: bool = False
    reject_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_idx": self.entry_idx,
            "exit_idx": self.exit_idx,
            "direction": self.direction,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "pnl": self.pnl,
            "reason": self.reason,
            "quantity": self.quantity,
            "session_date": self.session_date,
            "entry_time": self.entry_time,
            "exit_time": self.exit_time,
            "rejected": self.rejected,
            "reject_reason": self.reject_reason,
        }


@dataclass
class BacktestResult:
    strategy: str
    metrics: Metrics
    trades: list[BacktestTrade] = field(default_factory=list)
    train_metrics: Metrics | None = None
    test_metrics: Metrics | None = None
    oos_metrics: Metrics | None = None
    holdout_metrics: Metrics | None = None
    fold_metrics: list[dict[str, Any]] = field(default_factory=list)
    winner_declared: bool = False
    winner_reason: str = ""
    notes: list[str] = field(default_factory=list)
    data_label: str = "research"  # research | synthetic_smoke
    partitions: dict[str, Any] = field(default_factory=dict)
    rejections: dict[str, int] = field(default_factory=dict)
    ending_cash: float | None = None
    ending_equity: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "metrics": self.metrics.to_dict(),
            "train_metrics": self.train_metrics.to_dict() if self.train_metrics else None,
            "test_metrics": self.test_metrics.to_dict() if self.test_metrics else None,
            "oos_metrics": self.oos_metrics.to_dict() if self.oos_metrics else None,
            "holdout_metrics": self.holdout_metrics.to_dict() if self.holdout_metrics else None,
            "fold_metrics": self.fold_metrics,
            "winner_declared": self.winner_declared,
            "winner_reason": self.winner_reason,
            "trades": len(self.trades),
            "trade_sample": [t.to_dict() for t in self.trades[:20]],
            "notes": self.notes,
            "data_label": self.data_label,
            "partitions": self.partitions,
            "rejections": dict(self.rejections),
            "ending_cash": self.ending_cash,
            "ending_equity": self.ending_equity,
        }


SignalFn = Callable[[pd.DataFrame, int], str]
# returns "LONG_CE" | "LONG_PE" | "FLAT" using only rows[:i+1]


def _parse_ts(val: Any) -> datetime:
    if isinstance(val, datetime):
        dt = val
    elif isinstance(val, pd.Timestamp):
        if pd.isna(val):
            raise BacktestDataError("invalid_timestamp:NaT")
        dt = val.to_pydatetime()
    else:
        s = str(val).strip()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError as exc:
            raise BacktestDataError(f"invalid_timestamp:{val!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    else:
        dt = dt.astimezone(IST)
    return dt


def _parse_expiry(val: Any) -> date:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, pd.Timestamp):
        if pd.isna(val):
            raise BacktestDataError("invalid_expiry:NaT")
        return val.date()
    s = str(val).strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError as exc:
        raise BacktestDataError(f"invalid_expiry:{val!r}") from exc


def _qty_column(cols: set[str]) -> str | None:
    for c in QTY_COLS:
        if c in cols:
            return c
    return None


def _is_finite_number(val: Any) -> bool:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return False
    return math.isfinite(f)


def _validate_ohlc_row(o: float, h: float, l: float, c: float, vol: float, row_i: int) -> None:
    for name, val in (("open", o), ("high", h), ("low", l), ("close", c), ("volume", vol)):
        if not math.isfinite(val):
            raise BacktestDataError(f"row_{row_i}:non_finite:{name}")
    if vol < 0:
        raise BacktestDataError(f"row_{row_i}:negative_volume")
    if l > h:
        raise BacktestDataError(f"row_{row_i}:invalid_ohlc:low_gt_high")
    if not (l <= o <= h):
        raise BacktestDataError(f"row_{row_i}:invalid_ohlc:open_outside_range")
    if not (l <= c <= h):
        raise BacktestDataError(f"row_{row_i}:invalid_ohlc:close_outside_range")


def validate_options_frame(
    df: pd.DataFrame,
    *,
    allow_partial: bool = False,  # noqa: ARG001 — reserved
    max_quote_age_seconds: int = DEFAULT_MAX_QUOTE_AGE_SECONDS,
    min_days_to_expiry: int = 1,
) -> pd.DataFrame:
    """Validate and normalize evidence-safe options evaluation data.

    Fail closed on:
    - missing schema columns (including contract identity + quote timestamps)
    - non-strictly-increasing timestamps (never silently sorted)
    - non-weekday / holiday / outside 09:15-15:30 IST minutes
    - non-finite / inconsistent OHLC, negative volume, invalid quantity
    - crossed / non-positive quotes
    - stale or future quote timestamps
    - contract identity roll inside a session (next-session rolls allowed)
    - expiry below min DTE
    """
    data = df.copy()
    data.columns = [str(c).lower().strip() for c in data.columns]
    cols = set(data.columns)

    missing = (REQUIRED_SPOT | REQUIRED_QUOTES | REQUIRED_CONTRACT) - cols
    if missing:
        raise BacktestDataError(
            f"missing_required_columns:{sorted(missing)}. {BACKTEST_SCHEMA_HELP}"
        )
    qty_col = _qty_column(cols)
    if qty_col is None:
        raise BacktestDataError(
            f"missing_quantity_column: need one of {QTY_COLS}. {BACKTEST_SCHEMA_HELP}"
        )

    timestamps: list[datetime] = []
    for i, raw in enumerate(data["timestamp"].tolist()):
        try:
            timestamps.append(_parse_ts(raw))
        except BacktestDataError as exc:
            raise BacktestDataError(f"row_{i}:{exc}") from exc
    data["_ts"] = timestamps
    data["_session_date"] = [t.date() for t in timestamps]

    # Strictly increasing — do NOT silently sort causal data
    if any(timestamps[i] >= timestamps[i + 1] for i in range(len(timestamps) - 1)):
        raise BacktestDataError("timestamps_not_strictly_increasing")

    # Duplicate timestamps invalid
    if data["_ts"].duplicated().any():
        raise BacktestDataError("duplicate_timestamps")

    # Each row must be a weekday regular NSE minute in 09:15-15:30 IST
    for i, ts in enumerate(timestamps):
        d = ts.date()
        if d.weekday() >= 5:
            raise BacktestDataError(f"row_{i}:non_weekday:{d.isoformat()}")
        # Fail closed when year has no maintained holiday calendar (not just known holidays)
        if calendar_status(d) == "calendar_unknown":
            raise BacktestDataError(f"row_{i}:calendar_unknown:{d.year}")
        if is_nse_holiday(d):
            raise BacktestDataError(f"row_{i}:nse_holiday:{d.isoformat()}")
        # Strict minute bars — reject non-zero seconds/microseconds
        if ts.second != 0 or ts.microsecond != 0:
            raise BacktestDataError(
                f"row_{i}:sub_minute_timestamp:{ts.isoformat()}"
            )
        t = ts.time()
        # Regular session minutes: [09:15, 15:30] inclusive of last print convention
        if t < SESSION_OPEN or t > SESSION_CLOSE:
            raise BacktestDataError(
                f"row_{i}:outside_session_minutes:{ts.strftime('%H:%M')}"
            )

    # Finite / consistent OHLCV + positive quotes
    for col in ("ce_bid", "ce_ask", "pe_bid", "pe_ask", "open", "high", "low", "close", "volume"):
        if data[col].isna().any():
            raise BacktestDataError(f"missing_values:{col}")
        series = data[col].astype(float)
        if not series.map(math.isfinite).all():
            raise BacktestDataError(f"non_finite:{col}")
        if col == "volume":
            if (series < 0).any():
                raise BacktestDataError("negative_volume")
            continue
        if (series <= 0).any():
            raise BacktestDataError(f"non_positive:{col}")

    for i in range(len(data)):
        o = float(data.loc[data.index[i], "open"])
        h = float(data.loc[data.index[i], "high"])
        l = float(data.loc[data.index[i], "low"])
        c = float(data.loc[data.index[i], "close"])
        vol = float(data.loc[data.index[i], "volume"])
        _validate_ohlc_row(o, h, l, c, vol, i)

    ce_bid = data["ce_bid"].astype(float)
    ce_ask = data["ce_ask"].astype(float)
    pe_bid = data["pe_bid"].astype(float)
    pe_ask = data["pe_ask"].astype(float)

    if (ce_ask < ce_bid).any() or (pe_ask < pe_bid).any():
        raise BacktestDataError("crossed_quotes")

    qty = data[qty_col].astype(float)
    if (qty <= 0).any() or qty.isna().any():
        raise BacktestDataError("invalid_quantity")
    if not qty.map(math.isfinite).all():
        raise BacktestDataError("non_finite:quantity")
    if (qty != qty.astype(int)).any():
        raise BacktestDataError("quantity_must_be_integer")
    data["quantity"] = qty.astype(int)

    # Contract identity fields
    ce_sids: list[str] = []
    pe_sids: list[str] = []
    ce_exps: list[date] = []
    pe_exps: list[date] = []
    ce_strikes: list[float] = []
    pe_strikes: list[float] = []
    ce_qts: list[datetime] = []
    pe_qts: list[datetime] = []

    for i in range(len(data)):
        idx = data.index[i]
        ce_sid = str(data.loc[idx, "ce_security_id"]).strip()
        pe_sid = str(data.loc[idx, "pe_security_id"]).strip()
        if not ce_sid or ce_sid.lower() in {"nan", "none"}:
            raise BacktestDataError(f"row_{i}:invalid_ce_security_id")
        if not pe_sid or pe_sid.lower() in {"nan", "none"}:
            raise BacktestDataError(f"row_{i}:invalid_pe_security_id")
        try:
            ce_exp = _parse_expiry(data.loc[idx, "ce_expiry"])
            pe_exp = _parse_expiry(data.loc[idx, "pe_expiry"])
        except BacktestDataError as exc:
            raise BacktestDataError(f"row_{i}:{exc}") from exc
        try:
            ce_k = float(data.loc[idx, "ce_strike"])
            pe_k = float(data.loc[idx, "pe_strike"])
        except (TypeError, ValueError) as exc:
            raise BacktestDataError(f"row_{i}:invalid_strike") from exc
        if not math.isfinite(ce_k) or not math.isfinite(pe_k) or ce_k <= 0 or pe_k <= 0:
            raise BacktestDataError(f"row_{i}:invalid_strike")
        try:
            ce_qt = _parse_ts(data.loc[idx, "ce_quote_timestamp"])
            pe_qt = _parse_ts(data.loc[idx, "pe_quote_timestamp"])
        except BacktestDataError as exc:
            raise BacktestDataError(f"row_{i}:quote_timestamp:{exc}") from exc

        bar_ts = timestamps[i]
        # Quote not in the future vs bar
        if ce_qt > bar_ts:
            raise BacktestDataError(f"row_{i}:ce_quote_in_future")
        if pe_qt > bar_ts:
            raise BacktestDataError(f"row_{i}:pe_quote_in_future")
        ce_age = (bar_ts - ce_qt).total_seconds()
        pe_age = (bar_ts - pe_qt).total_seconds()
        if ce_age > max_quote_age_seconds:
            raise BacktestDataError(f"row_{i}:ce_quote_stale:{ce_age:.0f}s")
        if pe_age > max_quote_age_seconds:
            raise BacktestDataError(f"row_{i}:pe_quote_stale:{pe_age:.0f}s")

        # Min DTE vs session date
        session_d = bar_ts.date()
        ce_dte = (ce_exp - session_d).days
        pe_dte = (pe_exp - session_d).days
        if ce_dte < min_days_to_expiry:
            raise BacktestDataError(f"row_{i}:ce_dte_below_min:{ce_dte}<{min_days_to_expiry}")
        if pe_dte < min_days_to_expiry:
            raise BacktestDataError(f"row_{i}:pe_dte_below_min:{pe_dte}<{min_days_to_expiry}")

        ce_sids.append(ce_sid)
        pe_sids.append(pe_sid)
        ce_exps.append(ce_exp)
        pe_exps.append(pe_exp)
        ce_strikes.append(ce_k)
        pe_strikes.append(pe_k)
        ce_qts.append(ce_qt)
        pe_qts.append(pe_qt)

    data["_ce_security_id"] = ce_sids
    data["_pe_security_id"] = pe_sids
    data["_ce_expiry"] = ce_exps
    data["_pe_expiry"] = pe_exps
    data["_ce_strike"] = ce_strikes
    data["_pe_strike"] = pe_strikes
    data["_ce_quote_ts"] = ce_qts
    data["_pe_quote_ts"] = pe_qts

    # Contract identity stable within a session; next-session rolls allowed
    by_session: dict[date, list[int]] = {}
    for i, d in enumerate(data["_session_date"].tolist()):
        by_session.setdefault(d, []).append(i)
    for sess_day, idxs in by_session.items():
        ce_set = {(ce_sids[i], ce_exps[i], ce_strikes[i]) for i in idxs}
        pe_set = {(pe_sids[i], pe_exps[i], pe_strikes[i]) for i in idxs}
        if len(ce_set) > 1:
            raise BacktestDataError(
                f"ce_contract_roll_within_session:{sess_day.isoformat()}:{sorted(str(x) for x in ce_set)}"
            )
        if len(pe_set) > 1:
            raise BacktestDataError(
                f"pe_contract_roll_within_session:{sess_day.isoformat()}:{sorted(str(x) for x in pe_set)}"
            )

    close = data["close"].astype(float)
    if (
        (ce_bid == close).all()
        and (ce_ask == close).all()
        and (pe_bid == close).all()
        and (pe_ask == close).all()
    ):
        raise BacktestDataError("quotes_identical_to_spot_close")

    return data.reset_index(drop=True)


def session_force_close_idx(
    data: pd.DataFrame,
    entry_idx: int,
    *,
    minutes_before_close: int = _DEFAULT_TIME_EXIT_BEFORE_CLOSE,
) -> int:
    """Force-close bar index on the entry session at/before time-exit cutoff.

    Aligns with live ``time_exit_minutes_before_close`` (default 20 → 15:10 IST),
    not the last 15:30 session bar.
    """
    day = data.loc[entry_idx, "_session_date"]
    idxs = data.index[data["_session_date"] == day].tolist()
    if not idxs:
        return entry_idx
    close_dt = datetime.combine(day, SESSION_CLOSE, tzinfo=IST)
    cutoff = close_dt - timedelta(minutes=int(minutes_before_close))
    eligible = [i for i in idxs if data.loc[i, "_ts"] <= cutoff]
    if eligible:
        return int(eligible[-1])
    # No bar at/before cutoff: use first same-session bar (fail-closed early exit)
    return int(idxs[0])


def _ask_for(data: pd.DataFrame, idx: int, direction: str) -> float:
    if direction == "LONG_CE":
        return float(data.loc[idx, "ce_ask"])
    if direction == "LONG_PE":
        return float(data.loc[idx, "pe_ask"])
    raise BacktestDataError(f"bad_direction:{direction}")


def _bid_for(data: pd.DataFrame, idx: int, direction: str) -> float:
    if direction == "LONG_CE":
        return float(data.loc[idx, "ce_bid"])
    if direction == "LONG_PE":
        return float(data.loc[idx, "pe_bid"])
    raise BacktestDataError(f"bad_direction:{direction}")


def _validate_window_minutes(
    *,
    entry_start_minutes_after_open: int,
    entry_end_minutes_before_close: int,
    time_exit_minutes_before_close: int,
) -> None:
    """Same safe ranges as live RiskDefaults validation."""
    for name, val, lo, hi in (
        ("entry_start_minutes_after_open", entry_start_minutes_after_open, 0, 180),
        ("entry_end_minutes_before_close", entry_end_minutes_before_close, 0, 180),
        ("time_exit_minutes_before_close", time_exit_minutes_before_close, 1, 120),
    ):
        if not (lo <= int(val) <= hi):
            raise ValueError(f"{name}={val} out of safe range [{lo}, {hi}]")


class BacktestEngine:
    def __init__(
        self,
        cost_model: CostModel | None = None,
        *,
        stop_pct: float = 25.0,
        target_pct: float = 35.0,
        max_hold_bars: int = 60,
        starting_capital: float = 100_000.0,
        train_ratio: float = 0.5,
        oos_ratio: float = 0.25,
        holdout_ratio: float = 0.25,
        embargo_bars: int | None = None,
        data_label: str = "research",
        n_candidates: int = 1,
        max_premium_allocation_pct: float = 8.0,
        risk_per_trade_pct: float = 1.0,
        max_quote_age_seconds: int = DEFAULT_MAX_QUOTE_AGE_SECONDS,
        min_days_to_expiry: int = 1,
        entry_start_minutes_after_open: int = _DEFAULT_ENTRY_START_AFTER_OPEN,
        entry_end_minutes_before_close: int = _DEFAULT_ENTRY_END_BEFORE_CLOSE,
        time_exit_minutes_before_close: int = _DEFAULT_TIME_EXIT_BEFORE_CLOSE,
    ):
        _validate_window_minutes(
            entry_start_minutes_after_open=entry_start_minutes_after_open,
            entry_end_minutes_before_close=entry_end_minutes_before_close,
            time_exit_minutes_before_close=time_exit_minutes_before_close,
        )
        self.cost_model = cost_model or CostModel()
        self.stop_pct = stop_pct
        self.target_pct = target_pct
        self.max_hold_bars = max_hold_bars
        self.starting_capital = starting_capital
        self.train_ratio = train_ratio
        self.oos_ratio = oos_ratio
        self.holdout_ratio = holdout_ratio
        self.embargo_bars = embargo_bars if embargo_bars is not None else max_hold_bars
        self.data_label = data_label
        self.n_candidates = max(1, n_candidates)
        self.max_premium_allocation_pct = max_premium_allocation_pct
        self.risk_per_trade_pct = risk_per_trade_pct
        self.max_quote_age_seconds = max_quote_age_seconds
        self.min_days_to_expiry = min_days_to_expiry
        self.entry_start_minutes_after_open = int(entry_start_minutes_after_open)
        self.entry_end_minutes_before_close = int(entry_end_minutes_before_close)
        self.time_exit_minutes_before_close = int(time_exit_minutes_before_close)
        self.last_rejections: dict[str, int] = {}
        self.last_ending_cash: float = starting_capital

    def run(
        self,
        df: pd.DataFrame,
        signal_fn: SignalFn,
        *,
        strategy_name: str = "custom",
        already_validated: bool = False,
    ) -> BacktestResult:
        data = (
            df
            if already_validated
            else validate_options_frame(
                df,
                max_quote_age_seconds=self.max_quote_age_seconds,
                min_days_to_expiry=self.min_days_to_expiry,
            )
        )
        trades, rejections, ending_cash = self._simulate(data, signal_fn)
        self.last_rejections = dict(rejections)
        self.last_ending_cash = ending_cash
        pnls = [t.pnl for t in trades]
        daily = _daily_pnls(trades)
        metrics = compute_metrics(pnls, starting_capital=self.starting_capital, daily_pnls=daily)

        partitions = chronological_day_partitions(
            data,
            train_ratio=self.train_ratio,
            oos_ratio=self.oos_ratio,
            holdout_ratio=self.holdout_ratio,
            embargo_bars=self.embargo_bars,
        )
        train_tr, oos_tr, hold_tr = assign_trades_to_partitions(trades, data, partitions)
        train_m = compute_metrics(
            [t.pnl for t in train_tr],
            starting_capital=self.starting_capital,
            daily_pnls=_daily_pnls(train_tr),
        )
        oos_m = compute_metrics(
            [t.pnl for t in oos_tr],
            starting_capital=self.starting_capital,
            daily_pnls=_daily_pnls(oos_tr),
        )
        hold_m = compute_metrics(
            [t.pnl for t in hold_tr],
            starting_capital=self.starting_capital,
            daily_pnls=_daily_pnls(hold_tr),
        )

        oos_days = len(partitions.get("oos_days") or [])
        hold_days = len(partitions.get("holdout_days") or [])
        # Chronological OOS fold positivity: single OOS partition must be positive
        # when any OOS trades exist; empty OOS is handled by sample gates.
        oos_fold_ok = True
        if oos_tr and oos_m.net_pnl <= 0:
            oos_fold_ok = False

        fold_info = [
            {
                "partition": "development",
                "days": partitions["dev_days"],
                "trades": train_m.trades,
                "net_pnl": train_m.net_pnl,
            },
            {
                "partition": "out_of_sample",
                "days": partitions["oos_days"],
                "trades": oos_m.trades,
                "net_pnl": oos_m.net_pnl,
                "positive": oos_m.net_pnl > 0 if oos_tr else None,
            },
            {
                "partition": "final_holdout",
                "days": partitions["holdout_days"],
                "trades": hold_m.trades,
                "net_pnl": hold_m.net_pnl,
            },
            {
                "embargo_bars": self.embargo_bars,
                "purge_note": "trades spanning partition boundaries dropped",
            },
        ]

        synthetic = self.data_label == "synthetic_smoke"
        if synthetic:
            ok, why = False, "synthetic_smoke_ineligible_for_winner"
        else:
            # Per-strategy full gate including holdout (used for diagnostics only;
            # multi-candidate selection uses provisional-then-holdout once).
            ok, why = sufficient_for_winner(
                train_m,
                oos_m,
                holdout=hold_m,
                n_trials=self.n_candidates,
                oos_trading_days=oos_days,
                holdout_trading_days=hold_days,
                oos_fold_positive=oos_fold_ok,
            )

        return BacktestResult(
            strategy=strategy_name,
            metrics=metrics,
            trades=trades,
            train_metrics=train_m,
            test_metrics=oos_m,
            oos_metrics=oos_m,
            holdout_metrics=hold_m,
            fold_metrics=fold_info,
            winner_declared=ok,
            winner_reason=why,
            notes=[
                "next_bar_fills",
                "no_overlap",
                "direction_specific_option_quotes",
                "look_ahead_prevented",
                "session_force_close",
                "chronological_day_partitions",
                "purge_embargo_boundaries",
                "capital_risk_fidelity",
                "contract_identity_validated",
                f"data_label={self.data_label}",
            ],
            data_label=self.data_label,
            partitions={
                "dev_days": partitions["dev_days"],
                "oos_days": partitions["oos_days"],
                "holdout_days": partitions["holdout_days"],
                "embargo_bars": self.embargo_bars,
            },
            rejections=dict(rejections),
            ending_cash=ending_cash,
            ending_equity=ending_cash,
        )

    def _affordable(
        self,
        *,
        cash: float,
        equity: float,
        entry_px: float,
        qty: int,
        entry_fees: float,
    ) -> tuple[bool, str]:
        """Premium + fees must fit cash; allocation and stop-risk caps (no force lot)."""
        if cash <= 0 or equity <= 0:
            return False, "equity_or_cash_depleted"
        if qty <= 0 or entry_px <= 0:
            return False, "invalid_size"
        notional = entry_px * qty
        required = notional + entry_fees
        if required > cash + 1e-6:
            return False, "insufficient_cash"
        max_prem = equity * (self.max_premium_allocation_pct / 100.0)
        if notional > max_prem + 1e-6:
            return False, "max_premium_allocation"
        risk_budget = equity * (self.risk_per_trade_pct / 100.0)
        expected_stop_loss = notional * (self.stop_pct / 100.0)
        if expected_stop_loss > risk_budget * 1.25 + 1e-6:
            return False, "risk_per_trade"
        return True, "ok"

    def _simulate(
        self, data: pd.DataFrame, signal_fn: SignalFn
    ) -> tuple[list[BacktestTrade], dict[str, int], float]:
        trades: list[BacktestTrade] = []
        rejections: dict[str, int] = {}
        cash = float(self.starting_capital)
        equity = float(self.starting_capital)
        i = 20  # warm-up within causal history
        n = len(data)
        while i < n - 1:
            if cash <= 0 or equity <= 0:
                rejections["equity_or_cash_depleted"] = rejections.get("equity_or_cash_depleted", 0) + 1
                break

            day = data.loc[i, "_session_date"]
            day_start = int(data.index[data["_session_date"] == day][0])
            if i - day_start < 20:
                i += 1
                continue

            hist = data.iloc[: i + 1]
            direction = signal_fn(hist, i)
            if direction not in {"LONG_CE", "LONG_PE"}:
                i += 1
                continue

            entry_idx = i + 1
            if entry_idx >= n:
                break
            if data.loc[entry_idx, "_session_date"] != day:
                i += 1
                continue

            # Live-aligned entry window: no entry before 09:35 / after 14:30 (defaults)
            entry_ts = data.loc[entry_idx, "_ts"]
            open_dt = datetime.combine(day, SESSION_OPEN, tzinfo=IST)
            close_dt = datetime.combine(day, SESSION_CLOSE, tzinfo=IST)
            mins_since_open = (entry_ts - open_dt).total_seconds() / 60.0
            mins_to_close = (close_dt - entry_ts).total_seconds() / 60.0
            if mins_since_open < self.entry_start_minutes_after_open:
                rejections["entry_before_window"] = rejections.get("entry_before_window", 0) + 1
                i += 1
                continue
            if mins_to_close < self.entry_end_minutes_before_close:
                rejections["entry_after_window"] = rejections.get("entry_after_window", 0) + 1
                i += 1
                continue

            qty = int(data.loc[entry_idx, "quantity"])
            entry_raw = _ask_for(data, entry_idx, direction)
            entry_px = self.cost_model.apply_slippage_price(entry_raw, "BUY")
            entry_fees = self.cost_model.fees(entry_px, qty, "BUY")

            ok, reason = self._affordable(
                cash=cash,
                equity=equity,
                entry_px=entry_px,
                qty=qty,
                entry_fees=entry_fees,
            )
            if not ok:
                rejections[reason] = rejections.get(reason, 0) + 1
                i += 1  # skip signal; never record as a trade
                continue

            # Debit cash at entry
            cash -= entry_px * qty + entry_fees

            stop = entry_px * (1.0 - self.stop_pct / 100.0)
            target = entry_px * (1.0 + self.target_pct / 100.0)
            force_idx = session_force_close_idx(
                data,
                entry_idx,
                minutes_before_close=self.time_exit_minutes_before_close,
            )
            last_j = min(entry_idx + self.max_hold_bars, force_idx, n - 1)

            exit_idx = last_j
            exit_px = self.cost_model.apply_slippage_price(_bid_for(data, last_j, direction), "SELL")
            reason_exit = "session_end" if last_j == force_idx else "time"

            for j in range(entry_idx + 1, last_j + 1):
                if data.loc[j, "_session_date"] != day:
                    exit_idx = j - 1 if j - 1 >= entry_idx else entry_idx
                    bid = _bid_for(data, exit_idx, direction)
                    exit_px = self.cost_model.apply_slippage_price(bid, "SELL")
                    reason_exit = "session_end"
                    break
                bid = _bid_for(data, j, direction)
                if bid <= stop:
                    exit_idx = j
                    exit_px = self.cost_model.apply_slippage_price(bid, "SELL")
                    reason_exit = "stop"
                    break
                if bid >= target:
                    exit_idx = j
                    exit_px = self.cost_model.apply_slippage_price(bid, "SELL")
                    reason_exit = "target"
                    break
            else:
                bid = _bid_for(data, last_j, direction)
                exit_px = self.cost_model.apply_slippage_price(bid, "SELL")
                exit_idx = last_j
                reason_exit = "session_end" if last_j == force_idx else "time"

            exit_fees = self.cost_model.fees(exit_px, qty, "SELL")
            # Credit exit proceeds
            cash += exit_px * qty - exit_fees
            pnl = (exit_px - entry_px) * qty - entry_fees - exit_fees
            equity = cash  # liquid equity after settlement
            trades.append(
                BacktestTrade(
                    entry_idx=entry_idx,
                    exit_idx=exit_idx,
                    direction=direction,
                    entry_price=entry_px,
                    exit_price=exit_px,
                    pnl=pnl,
                    reason=reason_exit,
                    quantity=qty,
                    session_date=str(day),
                    entry_time=str(data.loc[entry_idx, "_ts"]),
                    exit_time=str(data.loc[exit_idx, "_ts"]),
                )
            )
            i = exit_idx + 1  # no overlapping

        return trades, rejections, cash


def _daily_pnls(trades: Sequence[BacktestTrade]) -> list[float]:
    by_day: dict[str, float] = {}
    for t in trades:
        key = t.session_date or "unknown"
        by_day[key] = by_day.get(key, 0.0) + t.pnl
    return [by_day[k] for k in sorted(by_day.keys())]


def chronological_day_partitions(
    data: pd.DataFrame,
    *,
    train_ratio: float = 0.5,
    oos_ratio: float = 0.25,
    holdout_ratio: float = 0.25,
    embargo_bars: int = 60,
) -> dict[str, Any]:
    """Split by trading day into non-overlapping dev / OOS / final-holdout.

    Embargo: drop ``embargo_bars`` bars at each partition boundary so no trade
    or signal window spans partitions (purge length ≥ max holding horizon).
    """
    days = sorted(data["_session_date"].unique(), key=lambda d: d)
    n = len(days)
    if n == 0:
        return {
            "dev_days": [],
            "oos_days": [],
            "holdout_days": [],
            "dev_idx": set(),
            "oos_idx": set(),
            "holdout_idx": set(),
        }

    n_dev = max(1, int(n * train_ratio))
    n_oos = max(1, int(n * oos_ratio)) if n >= 3 else 0
    if n_dev + n_oos >= n:
        n_dev = max(1, n - 2) if n >= 3 else n
        n_oos = 1 if n >= 2 else 0
    n_hold = n - n_dev - n_oos

    dev_days = days[:n_dev]
    oos_days = days[n_dev : n_dev + n_oos]
    hold_days = days[n_dev + n_oos :]

    def _indices_for(day_list: list) -> set[int]:
        if not day_list:
            return set()
        mask = data["_session_date"].isin(day_list)
        return set(data.index[mask].tolist())

    dev_idx = _indices_for(dev_days)
    oos_idx = _indices_for(oos_days)
    hold_idx = _indices_for(hold_days)

    if embargo_bars > 0 and dev_idx and oos_idx:
        dev_sorted = sorted(dev_idx)
        oos_sorted = sorted(oos_idx)
        purge_dev = set(dev_sorted[-embargo_bars:]) if len(dev_sorted) > embargo_bars else set(dev_sorted)
        purge_oos_head = set(oos_sorted[:embargo_bars]) if len(oos_sorted) > embargo_bars else set(oos_sorted)
        dev_idx -= purge_dev
        oos_idx -= purge_oos_head
    if embargo_bars > 0 and oos_idx and hold_idx:
        oos_sorted = sorted(oos_idx)
        hold_sorted = sorted(hold_idx)
        purge_oos = set(oos_sorted[-embargo_bars:]) if len(oos_sorted) > embargo_bars else set()
        purge_hold_head = set(hold_sorted[:embargo_bars]) if len(hold_sorted) > embargo_bars else set(hold_sorted)
        oos_idx -= purge_oos
        hold_idx -= purge_hold_head

    return {
        "dev_days": [str(d) for d in dev_days],
        "oos_days": [str(d) for d in oos_days],
        "holdout_days": [str(d) for d in hold_days],
        "dev_idx": dev_idx,
        "oos_idx": oos_idx,
        "holdout_idx": hold_idx,
        "n_hold": n_hold,
    }


def assign_trades_to_partitions(
    trades: Sequence[BacktestTrade],
    data: pd.DataFrame,
    partitions: dict[str, Any],
) -> tuple[list[BacktestTrade], list[BacktestTrade], list[BacktestTrade]]:
    """Assign trades wholly inside a partition; drop boundary-crossing trades."""
    train: list[BacktestTrade] = []
    oos: list[BacktestTrade] = []
    hold: list[BacktestTrade] = []
    dev_idx = partitions["dev_idx"]
    oos_idx = partitions["oos_idx"]
    hold_idx = partitions["holdout_idx"]

    for t in trades:
        span = set(range(t.entry_idx, t.exit_idx + 1))
        if t.entry_idx > 0:
            span.add(t.entry_idx - 1)
        if span <= dev_idx:
            train.append(t)
        elif span <= oos_idx:
            oos.append(t)
        elif span <= hold_idx:
            hold.append(t)
    return train, oos, hold


# ---- Default causal signal candidates (history through bar i only) ----------


def _session_window(hist: pd.DataFrame, i: int) -> pd.DataFrame:
    """Bars of the same session date as bar i only (indicator reset)."""
    sub = hist.iloc[: i + 1]
    if "_session_date" not in sub.columns:
        return sub
    day = sub.iloc[-1]["_session_date"]
    return sub.loc[sub["_session_date"] == day]


def signal_or_vwap_breakout(hist: pd.DataFrame, i: int) -> str:
    """OR/VWAP breakout — session-local, history through bar i only."""
    window = _session_window(hist, i)
    if len(window) < 15:
        return "FLAT"
    or_high = float(window.iloc[:15]["high"].max())
    or_low = float(window.iloc[:15]["low"].min())
    close = float(window.iloc[-1]["close"])
    typical = (window["high"] + window["low"] + window["close"]) / 3.0
    if "volume" not in window.columns:
        return "FLAT"
    vol = window["volume"].astype(float)
    if float(vol.sum()) <= 0:
        return "FLAT"
    vwap = float((typical * vol).sum() / float(vol.sum()))
    if close > or_high and close > vwap:
        return "LONG_CE"
    if close < or_low and close < vwap:
        return "LONG_PE"
    return "FLAT"


def signal_vwap_mean_reversion(hist: pd.DataFrame, i: int) -> str:
    """VWAP mean reversion — session-local, history through bar i only."""
    window = _session_window(hist, i)
    if len(window) < 20:
        return "FLAT"
    if "volume" not in window.columns:
        return "FLAT"
    typical = (window["high"] + window["low"] + window["close"]) / 3.0
    vol = window["volume"].astype(float)
    if float(vol.sum()) <= 0:
        return "FLAT"
    vwap = float((typical * vol).sum() / float(vol.sum()))
    close = float(window.iloc[-1]["close"])
    highs = window["high"].astype(float)
    lows = window["low"].astype(float)
    closes = window["close"].astype(float)
    prev_close = closes.shift(1)
    tr = pd.concat(
        [
            (highs - lows).abs(),
            (highs - prev_close).abs(),
            (lows - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = float(tr.iloc[-14:].mean()) if len(tr) >= 14 else float(tr.mean())
    threshold = max(atr * 0.6, 0.5)
    dist = close - vwap
    if dist <= -threshold:
        return "LONG_CE"
    if dist >= threshold:
        return "LONG_PE"
    return "FLAT"


def signal_volume_oi_momentum(hist: pd.DataFrame, i: int) -> str:
    """Volume/OI-confirmed momentum. Missing volume/OI => FLAT (fail closed)."""
    window = _session_window(hist, i)
    if len(window) < 20:
        return "FLAT"
    if "oi" not in window.columns:
        return "FLAT"
    if "volume" not in window.columns:
        return "FLAT"
    oi = window["oi"]
    if oi.isna().all():
        return "FLAT"
    last_oi = oi.iloc[-1]
    if pd.isna(last_oi):
        return "FLAT"

    close = float(window.iloc[-1]["close"])
    typical = (window["high"] + window["low"] + window["close"]) / 3.0
    vol = window["volume"].astype(float)
    if float(vol.sum()) <= 0:
        return "FLAT"
    vwap = float((typical * vol).sum() / float(vol.sum()))
    vol_ma = float(vol.iloc[-10:].mean()) if len(vol) >= 10 else float(vol.mean())
    last_vol = float(vol.iloc[-1])
    oi_series = oi.astype(float)
    oi_delta = float(oi_series.iloc[-1] - oi_series.iloc[-5]) if len(oi_series) >= 5 else 0.0

    if close > vwap and last_vol >= vol_ma * 1.05 and oi_delta > 0:
        return "LONG_CE"
    if close < vwap and last_vol >= vol_ma * 1.05 and oi_delta > 0:
        return "LONG_PE"
    return "FLAT"


# Back-compat alias
default_breakout_signal = signal_or_vwap_breakout


DEFAULT_CANDIDATES: dict[str, SignalFn] = {
    "or_vwap_breakout": signal_or_vwap_breakout,
    "vwap_mean_reversion": signal_vwap_mean_reversion,
    "volume_oi_momentum": signal_volume_oi_momentum,
}


def _default_contract_fields(day: date, *, min_dte: int = 2) -> dict[str, Any]:
    """Stable synthetic contract identity for smoke data."""
    # Expiry on a weekday at least min_dte after session day
    exp = day + timedelta(days=max(min_dte, 2))
    while exp.weekday() >= 5:
        exp += timedelta(days=1)
    return {
        "ce_security_id": f"CE-{exp.isoformat()}-100",
        "pe_security_id": f"PE-{exp.isoformat()}-100",
        "ce_expiry": exp.isoformat(),
        "pe_expiry": exp.isoformat(),
        "ce_strike": 100.0,
        "pe_strike": 100.0,
    }


def make_synthetic_options_df(
    n: int = 300,
    *,
    seed: int = 42,
    n_days: int = 3,
    with_oi: bool = True,
    quantity: int = 25,
    premium_scale: float = 1.0,
) -> pd.DataFrame:
    """Labelled synthetic smoke data — mechanics only, not evidence."""
    import numpy as np

    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []
    bars_per_day = max(30, n // max(n_days, 1))
    day = date(2026, 3, 10)
    while day.weekday() >= 5 or is_nse_holiday(day):
        day += timedelta(days=1)
    for d in range(n_days):
        while day.weekday() >= 5 or is_nse_holiday(day):
            day += timedelta(days=1)
        contract = _default_contract_fields(day)
        spot = 100.0 + d
        ce = (10.0 + d * 0.5) * premium_scale
        pe = (12.0 + d * 0.3) * premium_scale
        for m in range(bars_per_day):
            minute = 15 + m
            hour = 9 + minute // 60
            minute = minute % 60
            if hour > 15 or (hour == 15 and minute > 30):
                break
            ts = datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)
            spot = max(50.0, spot + float(rng.normal(0, 0.4)))
            ce = max(0.5, ce + float(rng.normal(0.02, 0.15)) + (0.05 if spot > 100 else -0.03))
            pe = max(0.5, pe + float(rng.normal(-0.01, 0.12)) + (0.05 if spot < 100 else -0.03))
            row = {
                "timestamp": ts.isoformat(),
                "open": spot,
                "high": spot + 0.5,
                "low": spot - 0.5,
                "close": spot,
                "volume": 1000 + m * 3,
                "ce_bid": round(ce * 0.99, 2),
                "ce_ask": round(ce * 1.01, 2),
                "pe_bid": round(pe * 0.99, 2),
                "pe_ask": round(pe * 1.01, 2),
                "quantity": int(quantity),
                "ce_quote_timestamp": ts.isoformat(),
                "pe_quote_timestamp": ts.isoformat(),
                **contract,
            }
            if with_oi:
                row["oi"] = 10_000 + m * 10 + d * 100
            rows.append(row)
            if len(rows) >= n:
                break
        if len(rows) >= n:
            break
        day += timedelta(days=1)
    return pd.DataFrame(rows)


def evaluate_strategies(
    df: pd.DataFrame,
    strategies: dict[str, SignalFn] | None = None,
    *,
    data_label: str = "research",
    **engine_kwargs: Any,
) -> dict[str, Any]:
    """Run candidates; select provisional leader from dev/OOS only; holdout once.

    Holdout results of non-leaders are never used to choose the winner.
    Synthetic smoke is always ineligible.
    """
    strategies = strategies or dict(DEFAULT_CANDIDATES)
    n_candidates = len(strategies)
    max_quote_age = int(engine_kwargs.get("max_quote_age_seconds", DEFAULT_MAX_QUOTE_AGE_SECONDS))
    min_dte = int(engine_kwargs.get("min_days_to_expiry", 1))

    if data_label == "synthetic_smoke":
        try:
            data = validate_options_frame(
                df, max_quote_age_seconds=max_quote_age, min_days_to_expiry=min_dte
            )
        except BacktestDataError:
            data = validate_options_frame(
                make_synthetic_options_df(n=max(len(df), 120)),
                max_quote_age_seconds=max_quote_age,
                min_days_to_expiry=min_dte,
            )
            data_label = "synthetic_smoke"
    else:
        data = validate_options_frame(
            df, max_quote_age_seconds=max_quote_age, min_days_to_expiry=min_dte
        )

    engine = BacktestEngine(
        data_label=data_label,
        n_candidates=n_candidates,
        **{k: v for k, v in engine_kwargs.items() if k != "quantity"},
    )
    results: list[BacktestResult] = []
    for name, fn in strategies.items():
        results.append(engine.run(data, fn, strategy_name=name, already_validated=True))

    if data_label == "synthetic_smoke":
        selection = {
            "winner": None,
            "reason": "synthetic_smoke_ineligible_for_winner",
            "n_trials": n_candidates,
            "data_label": data_label,
            "provisional_leader": None,
        }
    else:
        # Stage 1: provisional leader from development + OOS only (ignore holdout)
        eligible: list[tuple[BacktestResult, str]] = []
        for r in results:
            train_m = r.train_metrics
            oos_m = r.oos_metrics or r.test_metrics
            if train_m is None or oos_m is None:
                continue
            oos_days = len((r.partitions or {}).get("oos_days") or [])
            oos_fold_ok = True
            if oos_m.trades > 0 and oos_m.net_pnl <= 0:
                oos_fold_ok = False
            ok, why = provisional_leader_eligible(
                train_m,
                oos_m,
                n_trials=n_candidates,
                oos_trading_days=oos_days,
                oos_fold_positive=oos_fold_ok,
            )
            # Annotate diagnostic only — do not use holdout here
            r.winner_declared = False
            r.winner_reason = f"provisional:{why}" if not ok else "provisional_eligible"
            if ok:
                eligible.append((r, why))

        if not eligible:
            selection = {
                "winner": None,
                "reason": "no_strategy_met_out_of_sample_thresholds",
                "n_trials": n_candidates,
                "data_label": data_label,
                "provisional_leader": None,
            }
        else:
            # At most one provisional leader: best OOS expectancy among eligible
            def _oos_exp(item: tuple[BacktestResult, str]) -> float:
                m = item[0].oos_metrics or item[0].test_metrics
                return m.expectancy if m else -1e18

            leader, _ = max(eligible, key=_oos_exp)
            # Stage 2: untouched holdout used exactly once for the provisional leader
            hold_m = leader.holdout_metrics
            train_m = leader.train_metrics
            oos_m = leader.oos_metrics or leader.test_metrics
            hold_days = len((leader.partitions or {}).get("holdout_days") or [])
            oos_days = len((leader.partitions or {}).get("oos_days") or [])
            oos_fold_ok = not (oos_m and oos_m.trades > 0 and oos_m.net_pnl <= 0)
            if train_m is None or oos_m is None or hold_m is None:
                final_ok, final_why = False, "missing_partition_metrics"
            else:
                final_ok, final_why = sufficient_for_winner(
                    train_m,
                    oos_m,
                    holdout=hold_m,
                    n_trials=n_candidates,
                    oos_trading_days=oos_days,
                    holdout_trading_days=hold_days,
                    oos_fold_positive=oos_fold_ok,
                )
            leader.winner_declared = final_ok
            leader.winner_reason = final_why
            # Ensure non-leaders do not claim winner via holdout shopping
            for r in results:
                if r.strategy != leader.strategy:
                    r.winner_declared = False
                    if not str(r.winner_reason).startswith("provisional"):
                        r.winner_reason = "not_provisional_leader"
            selection = {
                "winner": leader.strategy if final_ok else None,
                "reason": final_why,
                "n_trials": n_candidates,
                "data_label": data_label,
                "provisional_leader": leader.strategy,
            }

    return {
        "results": [r.to_dict() for r in results],
        "selection": selection,
        "candidates": list(strategies.keys()),
        "n_trials": n_candidates,
        "data_label": data_label,
        "schema": BACKTEST_SCHEMA_HELP,
        "min_oos_days": DEFAULT_MIN_OOS_DAYS,
        "min_holdout_days": DEFAULT_MIN_HOLDOUT_DAYS,
    }


def load_ohlcv_csv(path: str) -> pd.DataFrame:
    """Load CSV and validate options backtest schema."""
    df = pd.read_csv(path)
    df.columns = [str(c).lower().strip() for c in df.columns]
    return validate_options_frame(df)


# Legacy name used by older callers
def expanding_window_oos_folds(
    pnls: Sequence[float],
    *,
    n_folds: int = 3,
    min_train: int = 5,
) -> tuple[list[dict[str, Any]], list[float], list[float]]:
    """Deprecated trade-PnL folds kept for import compatibility."""
    n = len(pnls)
    if n == 0 or n_folds < 1:
        return [], [], []
    fold_info: list[dict[str, Any]] = []
    oos: list[float] = []
    last_train: list[float] = list(pnls)
    if n < min_train + 1:
        return (
            [{"fold": 0, "kind": "chronological_oos_insufficient", "train_trades": n, "test_trades": 0}],
            [],
            list(pnls),
        )
    test_budget = max(1, n // (n_folds + 1))
    train_end = max(min_train, n - test_budget * n_folds)
    train_end = min(train_end, n - 1)
    for fold in range(n_folds):
        if train_end >= n:
            break
        test_end = min(train_end + test_budget, n)
        if fold == n_folds - 1:
            test_end = n
        train_slice = list(pnls[:train_end])
        test_slice = list(pnls[train_end:test_end])
        if not test_slice:
            break
        train_m = compute_metrics(train_slice)
        test_m = compute_metrics(test_slice)
        fold_info.append(
            {
                "fold": fold,
                "kind": "expanding_window_chronological_oos",
                "train_end_idx": train_end,
                "test_end_idx": test_end,
                "train_trades": train_m.trades,
                "test_trades": test_m.trades,
                "train_net_pnl": train_m.net_pnl,
                "test_net_pnl": test_m.net_pnl,
            }
        )
        oos.extend(test_slice)
        last_train = train_slice
        train_end = test_end
    return fold_info, oos, last_train

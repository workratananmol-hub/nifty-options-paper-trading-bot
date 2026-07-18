"""Intraday candle sessionization in Asia/Kolkata.

Normalize current-session bars only. Reject duplicate, out-of-order, malformed,
or non-finite OHLCV inside the selected session. Fail closed — never silently
sort or dedupe defects away.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)

_REQUIRED = ("open", "high", "low", "close")


class CandleError(ValueError):
    """Raised when candle rows cannot be sessionized safely."""


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        dt = raw
    elif isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val):
            return None
        if val > 1e12:
            val /= 1000.0
        try:
            dt = datetime.fromtimestamp(val, tz=IST)
        except (OSError, OverflowError, ValueError):
            return None
    else:
        s = str(raw).strip()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M:%S"):
                try:
                    dt = datetime.strptime(s[:19], fmt)
                    break
                except ValueError:
                    continue
            else:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    else:
        dt = dt.astimezone(IST)
    return dt


def _required_float(row: dict[str, Any], key: str) -> float:
    if key not in row or row[key] is None or row[key] == "":
        raise CandleError(f"missing_field:{key}")
    try:
        val = float(row[key])
    except (TypeError, ValueError) as exc:
        raise CandleError(f"invalid_field:{key}") from exc
    if not math.isfinite(val):
        raise CandleError(f"non_finite:{key}")
    return val


def _validate_ohlcv(o: float, h: float, l: float, c: float, vol: float) -> None:
    """Require finite OHLCV, nonnegative volume, and internal OHLC consistency."""
    for name, val in (("open", o), ("high", h), ("low", l), ("close", c), ("volume", vol)):
        if not math.isfinite(val):
            raise CandleError(f"non_finite:{name}")
    if vol < 0:
        raise CandleError("negative_volume")
    if l > h:
        raise CandleError("invalid_ohlc:low_gt_high")
    if not (l <= o <= h):
        raise CandleError("invalid_ohlc:open_outside_range")
    if not (l <= c <= h):
        raise CandleError("invalid_ohlc:close_outside_range")


def _row_ohlcv(row: dict[str, Any]) -> tuple[float, float, float, float, float]:
    o = _required_float(row, "open")
    h = _required_float(row, "high")
    l = _required_float(row, "low")
    c = _required_float(row, "close")
    vol_raw = row.get("volume")
    if vol_raw is None or vol_raw == "":
        vol = 0.0
    else:
        try:
            vol = float(vol_raw)
        except (TypeError, ValueError) as exc:
            raise CandleError("invalid_field:volume") from exc
    _validate_ohlcv(o, h, l, c, vol)
    return o, h, l, c, vol


def sessionize_candles(
    candles: list[dict[str, Any]],
    *,
    as_of: datetime,
    session_date: date | None = None,
    open_time: time = SESSION_OPEN,
    close_time: time = SESSION_CLOSE,
    exclude_forming_bar: bool = True,
) -> list[dict[str, Any]]:
    """Return current-session OHLCV rows only.

    - Timestamps normalized to Asia/Kolkata
    - Cross-day rows outside session_date are filtered (allowed)
    - Within the selected session, raw feed must be strictly increasing by
      minute with no duplicates — defects raise CandleError (fail closed)
    - Only bars within [open, close) on session_date
    - Excludes future bars (ts > as_of)
    - Optionally excludes still-forming current minute bar
    - Fails closed when a row lacks timestamp, non-finite OHLC, or bad volume
    """
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=IST)
    else:
        as_of = as_of.astimezone(IST)
    day = session_date or as_of.date()
    session_start = datetime.combine(day, open_time, tzinfo=IST)
    session_end = datetime.combine(day, close_time, tzinfo=IST)

    cutoff = as_of
    if exclude_forming_bar:
        cutoff = as_of.replace(second=0, microsecond=0)

    ordered: list[dict[str, Any]] = []
    last_minute: datetime | None = None
    seen_minutes: set[datetime] = set()

    for row in candles:
        if not isinstance(row, dict):
            raise CandleError("invalid_row_type")
        ts_raw = row.get("timestamp") if row.get("timestamp") is not None else row.get("start_Time")
        if ts_raw is None and "time" in row:
            ts_raw = row.get("time")
        ts = _parse_ts(ts_raw)
        if ts is None:
            raise CandleError("invalid_or_missing_timestamp")

        o, h, l, c, vol = _row_ohlcv(row)

        minute = ts.replace(second=0, microsecond=0)
        # Cross-day / out-of-session filtering is intentional
        if minute.date() != day:
            continue
        if minute < session_start or minute >= session_end:
            continue
        if minute > as_of:
            continue
        if exclude_forming_bar and minute >= cutoff:
            continue

        # Within selected session: reject duplicates and out-of-order raw feed
        if minute in seen_minutes:
            raise CandleError(f"duplicate_session_minute:{minute.strftime('%H:%M')}")
        if last_minute is not None and minute <= last_minute:
            raise CandleError(
                f"out_of_order_session_minute:{minute.strftime('%H:%M')}"
                f"<=previous:{last_minute.strftime('%H:%M')}"
            )
        seen_minutes.add(minute)
        last_minute = minute

        ordered.append(
            {
                "timestamp": minute.isoformat(),
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": vol,
            }
        )

    return ordered


def session_ohlcv_arrays(
    candles: list[dict[str, Any]],
) -> tuple[list[float], list[float], list[float], list[float], list[float]]:
    """Extract row-aligned OHLCV arrays from already-sessionized candles."""
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    opens: list[float] = []
    volumes: list[float] = []
    for c in candles:
        opens.append(float(c["open"]))
        highs.append(float(c["high"]))
        lows.append(float(c["low"]))
        closes.append(float(c["close"]))
        volumes.append(float(c.get("volume") or 0.0))
    return opens, highs, lows, closes, volumes


def validate_opening_window(
    candles: list[dict[str, Any]],
    *,
    session_date: date | None = None,
    open_time: time = SESSION_OPEN,
    bars: int = 15,
) -> tuple[bool, str]:
    """Require a complete, single-session opening window for OR/VWAP signals.

    Opening window = first ``bars`` minute bars from session open (default
    09:15–09:29 inclusive = 15 bars). Fail closed on missing, duplicate,
    out-of-order (raw order, not sorted), malformed, non-finite, non-monotonic,
    or cross-day bars. Does not silently sort or use later bars as substitutes.
    """
    if bars <= 0:
        return False, "invalid_or_bars"
    if not candles:
        return False, "missing_opening_candles"

    parsed: list[tuple[datetime, dict[str, Any]]] = []
    for row in candles:
        if not isinstance(row, dict):
            return False, "malformed_opening_row"
        ts = _parse_ts(row.get("timestamp"))
        if ts is None:
            return False, "invalid_opening_timestamp"
        try:
            o, h, l, c, vol = _row_ohlcv(row)
        except CandleError as exc:
            return False, str(exc)
        # keep parsed ohlcv validation side-effect only
        _ = (o, h, l, c, vol)
        parsed.append((ts, row))

    minutes = [t.replace(second=0, microsecond=0) for t, _ in parsed]
    if len(minutes) != len(set(minutes)):
        return False, "duplicate_opening_minutes"

    day = session_date or minutes[0].date()
    expected_start = datetime.combine(day, open_time, tzinfo=IST)

    # Cross-day before order: more specific defect when a foreign session appears
    if any(t.date() != day for t, _ in parsed):
        return False, "cross_day_opening_candles"

    # Raw chronological order required — do not sort to "fix" defects
    for i in range(1, len(minutes)):
        if minutes[i] <= minutes[i - 1]:
            return False, (
                f"out_of_order_opening_minutes:"
                f"{minutes[i].strftime('%H:%M')}<=previous:{minutes[i - 1].strftime('%H:%M')}"
            )

    expected = [expected_start + timedelta(minutes=i) for i in range(bars)]
    by_minute = {t.replace(second=0, microsecond=0): row for t, row in parsed}

    for exp in expected:
        if exp not in by_minute:
            return False, f"missing_opening_bar:{exp.strftime('%H:%M')}"

    for i in range(1, bars):
        if expected[i] <= expected[i - 1]:
            return False, "non_monotonic_opening_window"

    first_ts = minutes[0]
    if first_ts < expected_start:
        return False, "pre_open_bars_in_window"

    return True, "ok"


def opening_window_ohlc(
    candles: list[dict[str, Any]],
    *,
    bars: int = 15,
    session_date: date | None = None,
    open_time: time = SESSION_OPEN,
) -> tuple[float | None, float | None, str]:
    """Return OR high/low only when the full opening window is valid.

    On any defect returns (None, None, reason) so strategies fail closed.
    """
    ok, reason = validate_opening_window(
        candles, session_date=session_date, open_time=open_time, bars=bars
    )
    if not ok:
        return None, None, reason

    day = session_date
    if day is None and candles:
        ts0 = _parse_ts(candles[0].get("timestamp"))
        day = ts0.date() if ts0 else None
    if day is None:
        return None, None, "missing_session_date"

    expected_start = datetime.combine(day, open_time, tzinfo=IST)
    by_minute: dict[datetime, dict[str, Any]] = {}
    for row in candles:
        ts = _parse_ts(row.get("timestamp"))
        if ts is None:
            continue
        minute = ts.replace(second=0, microsecond=0)
        by_minute[minute] = row

    highs: list[float] = []
    lows: list[float] = []
    for i in range(bars):
        minute = expected_start + timedelta(minutes=i)
        row = by_minute[minute]
        highs.append(float(row["high"]))
        lows.append(float(row["low"]))
    return max(highs), min(lows), "ok"

"""Lightweight technical indicators (no ta-lib dependency)."""

from __future__ import annotations

from typing import Sequence


def ema(values: Sequence[float], period: int) -> list[float | None]:
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    k = 2 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def sma(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period or period <= 0:
        return out
    window = 0.0
    for i, v in enumerate(values):
        window += v
        if i >= period:
            window -= values[i - period]
        if i >= period - 1:
            out[i] = window / period
    return out


def true_range(high: float, low: float, prev_close: float) -> float:
    return max(high - low, abs(high - prev_close), abs(low - prev_close))


def atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n < period + 1:
        return out
    trs: list[float] = []
    for i in range(n):
        if i == 0:
            trs.append(highs[i] - lows[i])
        else:
            trs.append(true_range(highs[i], lows[i], closes[i - 1]))
    first = sum(trs[1 : period + 1]) / period
    out[period] = first
    prev = first
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def vwap(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    volumes: Sequence[float],
) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    cum_pv = 0.0
    cum_v = 0.0
    for i in range(len(closes)):
        typical = (highs[i] + lows[i] + closes[i]) / 3.0
        vol = max(volumes[i], 0.0)
        cum_pv += typical * vol
        cum_v += vol
        out[i] = (cum_pv / cum_v) if cum_v > 0 else closes[i]
    return out


def adx(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> list[float | None]:
    """Wilder-style ADX approximation."""
    n = len(closes)
    out: list[float | None] = [None] * n
    if n < period * 2:
        return out

    plus_dm: list[float] = [0.0] * n
    minus_dm: list[float] = [0.0] * n
    tr: list[float] = [0.0] * n
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
        tr[i] = true_range(highs[i], lows[i], closes[i - 1])

    def wilder_smooth(arr: list[float]) -> list[float | None]:
        s: list[float | None] = [None] * n
        if n <= period:
            return s
        seed = sum(arr[1 : period + 1])
        s[period] = seed
        prev = seed
        for i in range(period + 1, n):
            prev = prev - (prev / period) + arr[i]
            s[i] = prev
        return s

    str_ = wilder_smooth(tr)
    s_plus = wilder_smooth(plus_dm)
    s_minus = wilder_smooth(minus_dm)
    dx: list[float | None] = [None] * n
    for i in range(n):
        if str_[i] is None or not str_[i]:
            continue
        pdi = 100.0 * (s_plus[i] or 0.0) / str_[i]
        mdi = 100.0 * (s_minus[i] or 0.0) / str_[i]
        denom = pdi + mdi
        dx[i] = 0.0 if denom == 0 else abs(pdi - mdi) / denom * 100.0

    # ADX is Wilder smooth of DX
    adx_vals: list[float | None] = [None] * n
    start = period * 2
    if start >= n:
        return adx_vals
    seed_dx = [d for d in dx[period + 1 : start + 1] if d is not None]
    if len(seed_dx) < period:
        return adx_vals
    prev = sum(seed_dx[-period:]) / period
    adx_vals[start] = prev
    for i in range(start + 1, n):
        if dx[i] is None:
            continue
        prev = (prev * (period - 1) + dx[i]) / period
        adx_vals[i] = prev
    return adx_vals


def opening_range(
    highs: Sequence[float], lows: Sequence[float], bars: int = 15
) -> tuple[float | None, float | None]:
    if not highs or bars <= 0:
        return None, None
    n = min(bars, len(highs))
    return max(highs[:n]), min(lows[:n])

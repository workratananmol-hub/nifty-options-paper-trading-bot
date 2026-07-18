"""Opening-range / VWAP trend breakout candidate (long options only)."""

from __future__ import annotations

from datetime import datetime

from src.models.types import Direction, MarketContext, Signal, SignalAction
from src.strategies.base import Strategy


class OpeningRangeVwapBreakout(Strategy):
    name = "or_vwap_breakout"

    def generate(self, ctx: MarketContext, *, now: datetime | None = None) -> Signal:
        ts = now or ctx.as_of
        spot = ctx.nifty_spot
        if spot is None or ctx.opening_range_high is None or ctx.opening_range_low is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "missing_or_or_spot", ts)
        if ctx.vwap is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "missing_vwap", ts)
        # ATR is mandatory for the breakout buffer — fail closed when missing
        if ctx.atr is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "atr_missing", ts)

        atr = ctx.atr
        buffer = max(atr * 0.05, 2.0)

        if spot > ctx.opening_range_high + buffer and spot > ctx.vwap:
            conf = 0.55
            if ctx.breadth_advance_pct is not None and ctx.breadth_advance_pct >= 55:
                conf += 0.1
            if ctx.adx is not None and ctx.adx >= 18:
                conf += 0.1
            if ctx.ema_fast and ctx.ema_slow and ctx.ema_fast >= ctx.ema_slow:
                conf += 0.05
            return Signal(
                SignalAction.ENTER,
                Direction.LONG_CE,
                min(conf, 0.95),
                self.name,
                "OR high break + VWAP support",
                ts,
                metadata={"or_high": ctx.opening_range_high, "vwap": ctx.vwap},
            )

        if spot < ctx.opening_range_low - buffer and spot < ctx.vwap:
            conf = 0.55
            if ctx.breadth_advance_pct is not None and ctx.breadth_advance_pct <= 45:
                conf += 0.1
            if ctx.adx is not None and ctx.adx >= 18:
                conf += 0.1
            if ctx.ema_fast and ctx.ema_slow and ctx.ema_fast <= ctx.ema_slow:
                conf += 0.05
            return Signal(
                SignalAction.ENTER,
                Direction.LONG_PE,
                min(conf, 0.95),
                self.name,
                "OR low break + VWAP resistance",
                ts,
                metadata={"or_low": ctx.opening_range_low, "vwap": ctx.vwap},
            )

        return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.2, self.name, "inside_or_or_no_vwap_align", ts)

    def explain(self) -> dict:
        base = super().explain()
        base.update(
            {
                "logic": (
                    "Enter long CE after opening-range high break with spot above VWAP; "
                    "long PE on OR low break below VWAP. ATR buffer is mandatory. "
                    "No BankNifty confirmation is claimed unless a real tested gate exists."
                ),
                "filters": ["ATR buffer (mandatory)", "optional breadth", "optional ADX", "EMA align"],
            }
        )
        return base

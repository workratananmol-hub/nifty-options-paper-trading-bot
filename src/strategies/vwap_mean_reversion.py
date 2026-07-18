"""VWAP mean-reversion candidate — fade extensions only with low ADX."""

from __future__ import annotations

from datetime import datetime

from src.models.types import Direction, MarketContext, Signal, SignalAction
from src.strategies.base import Strategy


class VwapMeanReversion(Strategy):
    name = "vwap_mean_reversion"

    def generate(self, ctx: MarketContext, *, now: datetime | None = None) -> Signal:
        ts = now or ctx.as_of
        if ctx.nifty_spot is None or ctx.vwap is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "missing_inputs", ts)
        # Mandatory regime inputs — fail closed when missing (never trade "ADX optional")
        if ctx.atr is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "atr_missing", ts)
        if ctx.adx is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "adx_missing", ts)

        # Prefer range regimes
        if ctx.adx >= 25:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.1, self.name, "trend_regime_adx_high", ts)

        dist = ctx.nifty_spot - ctx.vwap
        threshold = max(ctx.atr * 0.6, 15.0)

        if dist <= -threshold:
            return Signal(
                SignalAction.ENTER,
                Direction.LONG_CE,
                0.5,
                self.name,
                "spot extended below VWAP; fade toward mean",
                ts,
                metadata={"dist": dist, "threshold": threshold},
            )
        if dist >= threshold:
            return Signal(
                SignalAction.ENTER,
                Direction.LONG_PE,
                0.5,
                self.name,
                "spot extended above VWAP; fade toward mean",
                ts,
                metadata={"dist": dist, "threshold": threshold},
            )
        return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.2, self.name, "not_extended", ts)

    def explain(self) -> dict:
        base = super().explain()
        base.update(
            {
                "logic": "When ADX is not elevated, fade spot extensions away from VWAP using long options only.",
                "risk_note": "Mean reversion fails in strong trends; ADX and ATR filters are mandatory (fail closed if missing).",
            }
        )
        return base

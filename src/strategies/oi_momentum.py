"""OI / liquidity-confirmed momentum candidate."""

from __future__ import annotations

from datetime import datetime

from src.models.types import Direction, MarketContext, Signal, SignalAction
from src.strategies.base import Strategy


class OILiquidityMomentum(Strategy):
    name = "oi_liquidity_momentum"

    def generate(self, ctx: MarketContext, *, now: datetime | None = None) -> Signal:
        ts = now or ctx.as_of
        if ctx.nifty_spot is None or ctx.vwap is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "missing_price", ts)
        if ctx.liquidity_score is not None and ctx.liquidity_score < 35:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "poor_chain_liquidity", ts)

        bullish = ctx.nifty_spot > ctx.vwap
        if ctx.ema_fast is not None and ctx.ema_slow is not None:
            bullish = bullish and ctx.ema_fast >= ctx.ema_slow

        # PCR / walls soft confirmation
        conf = 0.45
        rationale_bits = []
        if bullish:
            if ctx.pcr_oi is not None and ctx.pcr_oi >= 0.9:
                conf += 0.1
                rationale_bits.append("supportive_pcr")
            if ctx.put_oi_wall is not None and ctx.nifty_spot > ctx.put_oi_wall:
                conf += 0.1
                rationale_bits.append("above_put_wall")
            if ctx.breadth_advance_pct is not None and ctx.breadth_advance_pct >= 55:
                conf += 0.1
                rationale_bits.append("breadth_ok")
            if conf < 0.55:
                return Signal(SignalAction.NO_TRADE, Direction.FLAT, conf, self.name, "momentum_unconfirmed", ts)
            return Signal(
                SignalAction.ENTER,
                Direction.LONG_CE,
                min(conf, 0.9),
                self.name,
                "OI/liquidity confirmed upside momentum: " + ",".join(rationale_bits),
                ts,
            )

        # bearish
        conf = 0.45
        rationale_bits = []
        if ctx.pcr_oi is not None and ctx.pcr_oi <= 0.85:
            conf += 0.1
            rationale_bits.append("low_pcr")
        if ctx.call_oi_wall is not None and ctx.nifty_spot < ctx.call_oi_wall:
            conf += 0.1
            rationale_bits.append("below_call_wall")
        if ctx.breadth_advance_pct is not None and ctx.breadth_advance_pct <= 45:
            conf += 0.1
            rationale_bits.append("weak_breadth")
        if ctx.nifty_spot < ctx.vwap and (ctx.ema_fast is None or ctx.ema_slow is None or ctx.ema_fast <= ctx.ema_slow):
            if conf >= 0.55:
                return Signal(
                    SignalAction.ENTER,
                    Direction.LONG_PE,
                    min(conf, 0.9),
                    self.name,
                    "OI/liquidity confirmed downside momentum: " + ",".join(rationale_bits),
                    ts,
                )
        return Signal(SignalAction.NO_TRADE, Direction.FLAT, conf, self.name, "momentum_unconfirmed", ts)

    def explain(self) -> dict:
        base = super().explain()
        base.update(
            {
                "logic": "Trade with price/VWAP/EMA direction only when PCR/OI walls/breadth confirm and chain liquidity is acceptable.",
            }
        )
        return base

"""Default regime-adaptive liquidity strategy combining multiple gates."""

from __future__ import annotations

from datetime import datetime

from src.models.types import Direction, MarketContext, Signal, SignalAction
from src.strategies.base import Strategy
from src.strategies.oi_momentum import OILiquidityMomentum
from src.strategies.opening_range import OpeningRangeVwapBreakout
from src.strategies.vwap_mean_reversion import VwapMeanReversion


class RegimeAdaptiveLiquidity(Strategy):
    """Combines price/VWAP/EMA/ATR/ADX, OR, breadth/BankNifty, OI/IV, liquidity.

    - High ADX / breakout structure → OR/VWAP breakout or OI momentum
    - Low ADX / mean extension → VWAP mean reversion
    - Missing ADX → no-trade (fail closed)
    - Always veto on event_risk, poor liquidity, missing critical context

    Numeric scores on signals are uncalibrated heuristic scores, not
    probabilities or AI confidence.
    """

    name = "regime_adaptive"

    def __init__(self) -> None:
        self._breakout = OpeningRangeVwapBreakout()
        self._mr = VwapMeanReversion()
        self._oi = OILiquidityMomentum()

    def generate(self, ctx: MarketContext, *, now: datetime | None = None) -> Signal:
        ts = now or ctx.as_of
        if ctx.event_risk:
            return Signal(
                SignalAction.NO_TRADE,
                Direction.FLAT,
                0.0,
                self.name,
                f"event_risk_veto:{ctx.event_risk_note or 'yes'}",
                ts,
            )
        if ctx.nifty_spot is None:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "missing_spot", ts)
        if ctx.liquidity_score is not None and ctx.liquidity_score < 30:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "liquidity_veto", ts)

        # Global risk soft veto: US VIX extreme if present
        us_vix = ctx.global_context.get("US_VIX") if ctx.global_context else None
        if us_vix is not None and us_vix >= 30:
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.0, self.name, "global_risk_us_vix", ts)

        adx = ctx.adx
        if adx is None:
            return Signal(
                SignalAction.NO_TRADE,
                Direction.FLAT,
                0.0,
                self.name,
                "adx_missing",
                ts,
            )

        trending = adx >= 20

        if trending:
            s1 = self._breakout.generate(ctx, now=ts)
            if s1.action == SignalAction.ENTER:
                return Signal(
                    s1.action,
                    s1.direction,
                    min(s1.heuristic_score + 0.05, 0.95),
                    self.name,
                    f"trend_regime->breakout: {s1.rationale}",
                    ts,
                    metadata={"child": self._breakout.name, **(s1.metadata or {})},
                )
            s2 = self._oi.generate(ctx, now=ts)
            if s2.action == SignalAction.ENTER:
                return Signal(
                    s2.action,
                    s2.direction,
                    s2.heuristic_score,
                    self.name,
                    f"trend_regime->oi_momentum: {s2.rationale}",
                    ts,
                    metadata={"child": self._oi.name, **(s2.metadata or {})},
                )
            return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.2, self.name, "trend_no_trigger", ts)

        # Range regime: prefer mean reversion
        s_mr = self._mr.generate(ctx, now=ts)
        if s_mr.action == SignalAction.ENTER:
            return Signal(
                s_mr.action,
                s_mr.direction,
                s_mr.heuristic_score,
                self.name,
                f"range_regime->mean_reversion: {s_mr.rationale}",
                ts,
                metadata={"child": self._mr.name, **(s_mr.metadata or {})},
            )

        return Signal(SignalAction.NO_TRADE, Direction.FLAT, 0.15, self.name, "no_regime_setup", ts)

    def explain(self) -> dict:
        base = super().explain()
        base.update(
            {
                "logic": (
                    "Regime switch: ADX missing → no-trade; ADX>=20 uses OR/VWAP breakout "
                    "and OI-momentum; lower ADX uses VWAP mean reversion. Liquidity and "
                    "event-risk gates always apply. Scores are uncalibrated heuristics."
                ),
                "children": [self._breakout.name, self._mr.name, self._oi.name],
                "contract": "nearest liquid expiry, CE/PE by direction, delta ~0.35-0.60, strict spread/OI/volume/top-book",
                "score_kind": "heuristic_score",
            }
        )
        return base

"""Strategy lab registry."""

from src.strategies.base import CompositeRegistry, Strategy
from src.strategies.contract_selector import ContractSelector
from src.strategies.oi_momentum import OILiquidityMomentum
from src.strategies.opening_range import OpeningRangeVwapBreakout
from src.strategies.regime_adaptive import RegimeAdaptiveLiquidity
from src.strategies.vwap_mean_reversion import VwapMeanReversion


def build_registry() -> CompositeRegistry:
    reg = CompositeRegistry()
    for s in (
        OpeningRangeVwapBreakout(),
        VwapMeanReversion(),
        OILiquidityMomentum(),
        RegimeAdaptiveLiquidity(),
    ):
        reg.register(s)
    return reg


__all__ = [
    "CompositeRegistry",
    "ContractSelector",
    "OILiquidityMomentum",
    "OpeningRangeVwapBreakout",
    "RegimeAdaptiveLiquidity",
    "Strategy",
    "VwapMeanReversion",
    "build_registry",
]

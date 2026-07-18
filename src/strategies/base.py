"""Strategy interfaces for long-only NIFTY options paper research."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from src.models.types import Direction, MarketContext, Signal, SignalAction, StrategyResult
from src.strategies.contract_selector import ContractSelector


class Strategy(ABC):
    name: str = "base"

    @abstractmethod
    def generate(self, ctx: MarketContext, *, now: datetime | None = None) -> Signal:
        raise NotImplementedError

    def explain(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "style": "defined-risk long options only",
            "holds_overnight": False,
            "sells_naked": False,
        }

    def evaluate(
        self,
        ctx: MarketContext,
        selector: ContractSelector | None = None,
        *,
        now: datetime | None = None,
    ) -> StrategyResult:
        signal = self.generate(ctx, now=now)
        selector = selector or ContractSelector()
        if signal.action != SignalAction.ENTER or signal.direction == Direction.FLAT:
            return StrategyResult(signal=signal, rejected=True, rejection_reasons=["no_entry_signal"])
        if ctx.event_risk:
            return StrategyResult(
                signal=signal,
                rejected=True,
                rejection_reasons=[f"event_risk_veto:{ctx.event_risk_note or 'flagged'}"],
            )
        result = selector.select(ctx, signal.direction)
        result.signal = signal
        return result


class CompositeRegistry:
    def __init__(self) -> None:
        self._strategies: dict[str, Strategy] = {}

    def register(self, strategy: Strategy) -> None:
        self._strategies[strategy.name] = strategy

    def get(self, name: str) -> Strategy:
        if name not in self._strategies:
            raise KeyError(f"Unknown strategy: {name}")
        return self._strategies[name]

    def all(self) -> list[Strategy]:
        return list(self._strategies.values())

    def names(self) -> list[str]:
        return list(self._strategies.keys())

"""Liquid option contract selector with fail-closed checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from src.config import RiskDefaults
from src.models.types import (
    ContractCandidate,
    Direction,
    MarketContext,
    OptionQuote,
    Signal,
    SignalAction,
    StrategyResult,
)


@dataclass
class ContractSelector:
    risk: RiskDefaults | None = None
    require_greeks: bool = False  # when True, missing delta rejects
    require_depth: bool = True

    def __post_init__(self) -> None:
        if self.risk is None:
            self.risk = RiskDefaults()

    def select(self, ctx: MarketContext, direction: Direction) -> StrategyResult:
        risk = self.risk or RiskDefaults()
        opt_type = "CE" if direction == Direction.LONG_CE else "PE"
        chain = [q for q in ctx.option_chain if q.option_type == opt_type]
        if not chain:
            dummy = Signal(
                action=SignalAction.NO_TRADE,
                direction=Direction.FLAT,
                heuristic_score=0.0,
                strategy="contract_selector",
                rationale="empty_chain",
                timestamp=ctx.as_of,
            )
            return StrategyResult(
                signal=dummy,
                rejected=True,
                rejection_reasons=["empty_option_chain"],
            )

        as_of = ctx.as_of.date() if hasattr(ctx.as_of, "date") else date.today()
        min_dte = int(risk.min_days_to_expiry)
        expiries = sorted(
            {
                q.expiry
                for q in chain
                if q.expiry and (q.expiry - as_of).days >= min_dte
            }
        )
        nearest = expiries[0] if expiries else None
        if nearest is None:
            # Distinguish 0-DTE-only chain from truly empty expiries
            any_expiry = sorted({q.expiry for q in chain if q.expiry})
            reason = "no_valid_expiry"
            if any_expiry and all((e - as_of).days < min_dte for e in any_expiry):
                reason = f"min_dte_rejected:dte<{min_dte}"
            return StrategyResult(
                signal=Signal(
                    action=SignalAction.NO_TRADE,
                    direction=Direction.FLAT,
                    heuristic_score=0.0,
                    strategy="contract_selector",
                    rationale=reason,
                    timestamp=ctx.as_of,
                ),
                rejected=True,
                rejection_reasons=[reason],
            )

        pool = [q for q in chain if q.expiry == nearest]
        candidates: list[ContractCandidate] = []
        for q in pool:
            cand = self._score(q, ctx, risk, as_of=as_of)
            candidates.append(cand)

        accepted = [c for c in candidates if c.accepted]
        accepted.sort(key=lambda c: c.score, reverse=True)
        candidates.sort(key=lambda c: c.score, reverse=True)

        placeholder = Signal(
            action=SignalAction.ENTER if accepted else SignalAction.NO_TRADE,
            direction=direction if accepted else Direction.FLAT,
            heuristic_score=accepted[0].score / 100.0 if accepted else 0.0,
            strategy="contract_selector",
            rationale="selected" if accepted else "all_rejected",
            timestamp=ctx.as_of,
        )
        if not accepted:
            reasons = []
            for c in candidates[:5]:
                reasons.extend(c.reasons)
            return StrategyResult(
                signal=placeholder,
                candidates=candidates,
                selected=None,
                rejected=True,
                rejection_reasons=list(dict.fromkeys(reasons)) or ["liquidity_filters_failed"],
            )
        return StrategyResult(
            signal=placeholder,
            candidates=candidates,
            selected=accepted[0],
            rejected=False,
            rejection_reasons=[],
        )

    def _score(
        self,
        q: OptionQuote,
        ctx: MarketContext,
        risk: RiskDefaults,
        *,
        as_of: date | None = None,
    ) -> ContractCandidate:
        reasons: list[str] = []
        score = 100.0

        day = as_of or (ctx.as_of.date() if hasattr(ctx.as_of, "date") else date.today())
        if q.expiry is not None:
            dte = (q.expiry - day).days
            if dte < int(risk.min_days_to_expiry):
                return ContractCandidate(
                    q, 0.0, False, [f"min_dte_rejected:dte={dte}<{risk.min_days_to_expiry}"]
                )

        # Fail closed: bid/ask required for paper fills
        if q.bid is None or q.ask is None or q.bid <= 0 or q.ask <= 0:
            return ContractCandidate(q, 0.0, False, ["missing_bid_ask"])
        if q.ask < q.bid:
            return ContractCandidate(q, 0.0, False, ["inverted_book"])

        spread = q.spread_pct
        if spread is None:
            return ContractCandidate(q, 0.0, False, ["spread_unavailable"])
        if spread > risk.max_spread_pct:
            reasons.append(f"spread_too_wide:{spread:.2f}>{risk.max_spread_pct}")
            return ContractCandidate(q, 0.0, False, reasons)
        score -= min(spread * 2.0, 30.0)

        # OI / volume — fail closed when missing
        if q.oi is None:
            return ContractCandidate(q, 0.0, False, ["missing_oi"])
        if q.oi < risk.min_option_oi:
            return ContractCandidate(q, 0.0, False, [f"oi_too_low:{q.oi}<{risk.min_option_oi}"])
        score += min(q.oi / 500.0, 20.0)

        if q.volume is None:
            return ContractCandidate(q, 0.0, False, ["missing_volume"])
        if q.volume < risk.min_option_volume:
            return ContractCandidate(q, 0.0, False, [f"volume_too_low:{q.volume}<{risk.min_option_volume}"])
        score += min(q.volume / 50.0, 10.0)

        if self.require_depth:
            if q.top_bid_qty is None or q.top_ask_qty is None:
                return ContractCandidate(q, 0.0, False, ["missing_top_book"])
            if q.top_bid_qty <= 0 or q.top_ask_qty <= 0:
                return ContractCandidate(q, 0.0, False, ["empty_top_book"])
            # When depth exists, require top-book quantity >= one lot on each side
            # (total selected size is enforced at fill/size time against full quantity)
            lot = q.lot_size or 0
            if lot > 0 and (q.top_bid_qty < lot or q.top_ask_qty < lot):
                return ContractCandidate(
                    q,
                    0.0,
                    False,
                    [
                        f"top_book_below_one_lot:bid={q.top_bid_qty},ask={q.top_ask_qty},lot={lot}"
                    ],
                )
            score += min((q.top_bid_qty + q.top_ask_qty) / 200.0, 10.0)

        # Delta preference when present; optional fail closed
        abs_delta = abs(q.delta) if q.delta is not None else None
        if abs_delta is None:
            if self.require_greeks:
                return ContractCandidate(q, 0.0, False, ["missing_delta"])
            score -= 5.0
            reasons.append("delta_missing_soft_penalty")
        else:
            if abs_delta < risk.preferred_delta_low or abs_delta > risk.preferred_delta_high:
                # soft reject for far OTM/ITM unless close to band
                if abs_delta < 0.20 or abs_delta > 0.75:
                    return ContractCandidate(
                        q, 0.0, False, [f"delta_out_of_band:{abs_delta:.2f}"]
                    )
                score -= 15.0
                reasons.append(f"delta_outside_preferred:{abs_delta:.2f}")
            else:
                score += 15.0

        # Prefer near ATM
        if ctx.nifty_spot is not None and q.strike:
            dist = abs(q.strike - ctx.nifty_spot) / max(ctx.nifty_spot, 1.0)
            score += max(0.0, 15.0 - dist * 500.0)

        if q.lot_size is None or q.lot_size <= 0:
            return ContractCandidate(q, 0.0, False, ["missing_lot_size"])

        return ContractCandidate(q, score, True, reasons or ["ok"])

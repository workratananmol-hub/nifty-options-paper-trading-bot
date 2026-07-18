"""Indian index option transaction cost model (approximate, paper research).

Rates reflect July 2026 NSE equity-index option conventions used for research:
- STT on option *sale* premium ~0.15% (configurable)
- GST 18% on brokerage + exchange transaction + SEBI + IPFT/other taxable charges
- IPFT included as a small premium-turnover charge
- Values are approximate research defaults, not a brokerage guarantee
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    """Approximate NSE index option costs on premium turnover (paper research).

    Label: APPROXIMATE — verify against your broker contract note before
    treating any fee as exact.
    """

    brokerage_per_order: float = 20.0  # flat INR per order side
    stt_sell_pct: float = 0.15  # STT on sell premium (options) ~0.15% as of mid-2024+
    exchange_txn_pct: float = 0.03503  # NSE txn charge ballpark on premium %
    sebi_turnover_pct: float = 0.0001  # SEBI turnover fee on premium %
    ipft_pct: float = 0.0005  # IPFT / other small taxable exchange charges on premium %
    stamp_buy_pct: float = 0.003  # stamp duty on buy side premium %
    gst_pct: float = 18.0  # GST on brokerage + exchange + SEBI + IPFT
    slippage_bps: float = 5.0
    # Round fee totals to paise (2 decimals) where practical
    round_to_paise: bool = True

    def notional(self, price: float, quantity: int) -> float:
        return max(price, 0.0) * max(quantity, 0)

    def slippage_amount(self, price: float, quantity: int, side: str) -> float:
        notional = self.notional(price, quantity)
        return notional * (self.slippage_bps / 10_000.0)

    def fee_breakdown(self, price: float, quantity: int, side: str) -> dict[str, float]:
        notional = self.notional(price, quantity)
        side_u = side.upper()
        brokerage = self.brokerage_per_order
        exchange = notional * (self.exchange_txn_pct / 100.0)
        sebi = notional * (self.sebi_turnover_pct / 100.0)
        ipft = notional * (self.ipft_pct / 100.0)
        stt = notional * (self.stt_sell_pct / 100.0) if side_u == "SELL" else 0.0
        stamp = notional * (self.stamp_buy_pct / 100.0) if side_u == "BUY" else 0.0
        # GST applies to brokerage + exchange transaction + SEBI + IPFT (taxable charges)
        gst_base = brokerage + exchange + sebi + ipft
        gst = gst_base * (self.gst_pct / 100.0)
        total = brokerage + exchange + sebi + ipft + stt + stamp + gst
        if self.round_to_paise:
            total = round(total + 1e-12, 2)
            brokerage = round(brokerage, 2)
            exchange = round(exchange, 4)
            sebi = round(sebi, 6)
            ipft = round(ipft, 6)
            stt = round(stt, 4)
            stamp = round(stamp, 4)
            gst = round(gst, 4)
        return {
            "brokerage": brokerage,
            "exchange": exchange,
            "sebi": sebi,
            "ipft": ipft,
            "stt": stt,
            "stamp": stamp,
            "gst": gst,
            "total": total,
        }

    def fees(self, price: float, quantity: int, side: str) -> float:
        return float(self.fee_breakdown(price, quantity, side)["total"])

    def estimate_entry_fees(self, premium: float, quantity: int) -> float:
        """Estimated BUY fees for cash/risk checks (pre-fill)."""
        # Use mid-ish premium; caller should pass ask if known
        return self.fees(premium, quantity, "BUY")

    def estimate_exit_fees(self, premium: float, quantity: int) -> float:
        """Estimated SELL fees for MTM / day-risk checks."""
        return self.fees(premium, quantity, "SELL")

    def apply_slippage_price(self, price: float, side: str) -> float:
        mult = self.slippage_bps / 10_000.0
        if side.upper() == "BUY":
            return price * (1.0 + mult)
        return max(price * (1.0 - mult), 0.01)

    def round_to_tick(self, price: float, tick_size: float = 0.05) -> float:
        if tick_size is None or tick_size <= 0:
            return price
        # nearest tick
        ticks = round(price / tick_size)
        return round(ticks * tick_size, 10)

    def round_buy_to_tick(self, price: float, tick_size: float = 0.05) -> float:
        if tick_size is None or tick_size <= 0:
            return price
        return round(math.ceil(price / tick_size - 1e-12) * tick_size, 10)

    def round_sell_to_tick(self, price: float, tick_size: float = 0.05) -> float:
        if tick_size is None or tick_size <= 0:
            return price
        return max(round(math.floor(price / tick_size + 1e-12) * tick_size, 10), tick_size)

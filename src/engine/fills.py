"""Paper fill simulation: buy at ask, sell at bid + slippage; reject stale quotes.

Enforces top-book depth coverage for total selected quantity and tick rounding.
"""

from __future__ import annotations

from datetime import datetime

from src.costs import CostModel
from src.models.types import Fill, OptionQuote


class FillError(ValueError):
    pass


def simulate_fill(
    quote: OptionQuote,
    *,
    side: str,
    lots: int,
    lot_size: int,
    cost_model: CostModel,
    now: datetime,
    max_quote_age_seconds: int = 120,
    tick_size: float = 0.05,
    require_depth: bool = True,
) -> Fill:
    if lots <= 0 or lot_size <= 0:
        raise FillError("invalid_lots_or_lot_size")
    if quote.bid is None or quote.ask is None:
        raise FillError("missing_bid_ask")
    if quote.bid <= 0 or quote.ask <= 0:
        raise FillError("non_positive_quote")
    if quote.ask < quote.bid:
        raise FillError("inverted_book")

    # Fail closed: quote must carry a retrieval timestamp for freshness checks
    if quote.timestamp is None:
        raise FillError("missing_quote_timestamp")

    ts = quote.timestamp
    if ts.tzinfo is not None and now.tzinfo is not None:
        age = abs((now - ts).total_seconds())
    else:
        n = now.replace(tzinfo=None) if now.tzinfo else now
        t = ts.replace(tzinfo=None) if ts.tzinfo else ts
        age = abs((n - t).total_seconds())
    if age > max_quote_age_seconds:
        raise FillError(f"stale_quote_age_sec={age:.0f}")

    side_u = side.upper()
    qty = lots * lot_size

    # Total selected quantity must be covered by top-of-book quantity (not merely one lot)
    if require_depth:
        if side_u == "BUY":
            depth = quote.top_ask_qty
            if depth is None:
                raise FillError("missing_top_ask_qty")
            if depth < qty:
                raise FillError(f"insufficient_ask_depth:need={qty},have={depth}")
        else:
            depth = quote.top_bid_qty
            if depth is None:
                raise FillError("missing_top_bid_qty")
            if depth < qty:
                raise FillError(f"insufficient_bid_depth:need={qty},have={depth}")

    raw = quote.ask if side_u == "BUY" else quote.bid
    slipped = cost_model.apply_slippage_price(raw, side_u)
    if side_u == "BUY":
        px = cost_model.round_buy_to_tick(slipped, tick_size)
    else:
        px = cost_model.round_sell_to_tick(slipped, tick_size)
    slip = cost_model.slippage_amount(raw, qty, side_u)
    # Also capture price-level slippage vs raw book
    price_slip = abs(px - raw) * qty
    slip = max(slip, price_slip)
    fees = cost_model.fees(px, qty, side_u)
    return Fill(
        side=side_u,
        price=px,
        quantity=qty,
        lots=lots,
        slippage=slip,
        fees=fees,
        timestamp=now,
        security_id=quote.security_id,
        symbol=quote.symbol,
    )

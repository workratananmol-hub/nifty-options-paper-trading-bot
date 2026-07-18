"""Optional global risk context via free yfinance snapshots.

Failures degrade to missing values — never fabricate prices.
Cached for >= 5 minutes when enabled.
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

GLOBAL_CONTEXT_TTL_SEC = 5 * 60.0

# Yahoo symbols used as research proxies only
GLOBAL_SYMBOLS: dict[str, str] = {
    "USDINR": "INR=X",
    "CRUDE": "CL=F",
    "GOLD": "GC=F",
    "SPX": "^GSPC",
    "NASDAQ": "^IXIC",
    "DOW": "^DJI",
    "NIKKEI": "^N225",
    "HANG_SENG": "^HSI",
    "US_VIX": "^VIX",
    "NIFTY_PROXY": "^NSEI",
    "BANKNIFTY_PROXY": "^NSEBANK",
}

_cache: dict[str, float | None] | None = None
_cache_ts: float = 0.0


def fetch_global_context(*, enabled: bool = False) -> dict[str, float | None]:
    """Return last close per proxy key; missing keys are None on failure.

    Cached for GLOBAL_CONTEXT_TTL_SEC when enabled. Disabled by default.
    """
    global _cache, _cache_ts
    result: dict[str, float | None] = {k: None for k in GLOBAL_SYMBOLS}
    if not enabled:
        return result
    now = time.monotonic()
    if _cache is not None and (now - _cache_ts) < GLOBAL_CONTEXT_TTL_SEC:
        return dict(_cache)
    try:
        import yfinance as yf  # type: ignore
    except ImportError:
        logger.info("yfinance not installed; global context unavailable")
        return result

    for key, ticker in GLOBAL_SYMBOLS.items():
        try:
            t = yf.Ticker(ticker)
            hist = t.history(period="5d")
            if hist is None or hist.empty:
                result[key] = None
                continue
            close = hist["Close"].dropna()
            if close.empty:
                result[key] = None
                continue
            result[key] = float(close.iloc[-1])
        except Exception as exc:  # noqa: BLE001
            logger.info("global context %s failed: %s", key, exc)
            result[key] = None
    _cache = dict(result)
    _cache_ts = time.monotonic()
    return result


def global_context_from_dict(data: dict[str, Any] | None) -> dict[str, float | None]:
    out: dict[str, float | None] = {k: None for k in GLOBAL_SYMBOLS}
    if not data:
        return out
    for k in out:
        v = data.get(k)
        if v is None or v == "":
            out[k] = None
        else:
            try:
                out[k] = float(v)
            except (TypeError, ValueError):
                out[k] = None
    return out

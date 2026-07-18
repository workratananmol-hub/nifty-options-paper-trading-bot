"""NIFTY 50 constituent loader with NSE CSV cache and bundled fallback."""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from src.config import DATA_CACHE_DIR, FIXTURES_DIR

logger = logging.getLogger(__name__)

NSE_CONSTITUENT_URL = (
    "https://archives.nseindia.com/content/indices/ind_nifty50list.csv"
)

# Bundled fallback — not guaranteed current; used only when network/CSV fails.
BUNDLED_NIFTY50 = [
    "ADANIENT",
    "ADANIPORTS",
    "APOLLOHOSP",
    "ASIANPAINT",
    "AXISBANK",
    "BAJAJ-AUTO",
    "BAJFINANCE",
    "BAJAJFINSV",
    "BEL",
    "BHARTIARTL",
    "BPCL",
    "BRITANNIA",
    "CIPLA",
    "COALINDIA",
    "DRREDDY",
    "EICHERMOT",
    "GRASIM",
    "HCLTECH",
    "HDFCBANK",
    "HDFCLIFE",
    "HEROMOTOCO",
    "HINDALCO",
    "HINDUNILVR",
    "ICICIBANK",
    "INDUSINDBK",
    "INFY",
    "ITC",
    "JSWSTEEL",
    "JIOFIN",
    "KOTAKBANK",
    "LT",
    "M&M",
    "MARUTI",
    "NESTLEIND",
    "NTPC",
    "ONGC",
    "POWERGRID",
    "RELIANCE",
    "SBILIFE",
    "SBIN",
    "SUNPHARMA",
    "TATACONSUM",
    "TATAMOTORS",
    "TATASTEEL",
    "TCS",
    "TECHM",
    "TITAN",
    "TRENT",
    "ULTRACEMCO",
    "WIPRO",
]


def _cache_path() -> Path:
    return DATA_CACHE_DIR / "nifty50_constituents.json"


def _parse_nse_csv(text: str) -> list[str]:
    reader = csv.DictReader(io.StringIO(text))
    symbols: list[str] = []
    for row in reader:
        # NSE CSV columns typically: Company Name, Industry, Symbol, Series, ISIN Code
        sym = (row.get("Symbol") or row.get("symbol") or "").strip()
        if sym:
            symbols.append(sym.upper())
    return symbols


def load_nifty50_constituents(
    *,
    use_network: bool = True,
    cache_dir: Path | None = None,
    timeout: float = 8.0,
) -> tuple[list[str], str]:
    """Return (symbols, source) where source is nse_csv|cache|bundled."""
    cache = (cache_dir or DATA_CACHE_DIR) / "nifty50_constituents.json"
    cache.parent.mkdir(parents=True, exist_ok=True)

    if use_network:
        try:
            req = Request(
                NSE_CONSTITUENT_URL,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; trading-bot-research/1.0)",
                    "Accept": "text/csv,text/plain,*/*",
                },
            )
            with urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            symbols = _parse_nse_csv(text)
            if len(symbols) >= 40:
                payload = {
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "source": "nse_csv",
                    "symbols": symbols,
                }
                cache.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                return symbols, "nse_csv"
            logger.warning("NSE CSV parsed too few symbols (%s)", len(symbols))
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            logger.info("NSE constituent fetch failed: %s", exc)

    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            symbols = [str(s).upper() for s in data.get("symbols", [])]
            if symbols:
                return symbols, "cache"
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            logger.info("Constituent cache unreadable: %s", exc)

    bundled_path = FIXTURES_DIR / "nifty50_symbols.json"
    if bundled_path.exists():
        try:
            data = json.loads(bundled_path.read_text(encoding="utf-8"))
            symbols = [str(s).upper() for s in data.get("symbols", data if isinstance(data, list) else [])]
            if symbols:
                return symbols, "bundled_file"
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    return list(BUNDLED_NIFTY50), "bundled"

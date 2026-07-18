"""Read-only Dhan market-data adapter.

IMPORTANT SAFETY:
- This module must never import or call Dhan order placement APIs.
- Forbidden: place_order, modify_order, cancel_order, and any execution surface.
- DhanReadOnlyAdapter exposes NO execution/order methods (not even blocking stubs).
- Allowed: security master, quotes, option chain, historical, OI/IV/Greeks when available.

Rate limits / cache (final guards):
- quote batch requests throttled to <= 1 request/sec
- expiry list cached for the session/day
- option chain cache TTL >= 3s
- candles cache TTL >= 60s
- security master cached in-memory for process life (refresh explicit)
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from src.config import (
    BANKNIFTY_UNDERLYING_ID,
    NIFTY_UNDERLYING_ID,
    Settings,
)
from src.data.security_master import (
    SEGMENT_IDX_I,
    SEGMENT_NSE_EQ,
    SEGMENT_NSE_FNO,
    Instrument,
    SecurityMaster,
    load_security_master,
)
from src.models.types import OptionQuote

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

# Explicit denylist used by safety tests and runtime guards (names only — never called)
FORBIDDEN_DHAN_METHODS = frozenset(
    {
        "place_order",
        "modify_order",
        "cancel_order",
        "place_slice_order",
        "cancel_all",
        "super_order",
        "forever_order",
        "convert_position",
    }
)

# Cache TTLs (seconds)
QUOTE_MIN_INTERVAL_SEC = 1.0
OPTION_CHAIN_TTL_SEC = 3.0
CANDLES_TTL_SEC = 60.0
EXPIRY_TTL_SEC = 6 * 3600.0  # session/day scale
GLOBAL_CONTEXT_TTL_SEC = 5 * 60.0

# Live LTP keys only — never previous close / last_close substitutes
_LTP_KEYS = ("last_price", "LTP", "ltp")
# Current OI only — never previous_oi
_OI_KEYS = ("oi", "open_interest")


class MarketDataSource(Protocol):
    def get_nifty_spot(self) -> float | None: ...
    def get_banknifty_spot(self) -> float | None: ...
    def get_india_vix(self) -> float | None: ...
    def get_option_chain(self, underlying_id: int = NIFTY_UNDERLYING_ID) -> list[OptionQuote]: ...
    def get_quote(self, security_id: str) -> OptionQuote | None: ...
    def get_historical_candles(
        self,
        security_id: str,
        *,
        interval_minutes: int = 1,
        days: int = 5,
    ) -> list[dict[str, Any]]: ...
    def get_security_master(self) -> SecurityMaster: ...


def _assert_no_order_surface(client: Any) -> None:
    """Runtime awareness only — we never call order methods on the client."""
    for name in FORBIDDEN_DHAN_METHODS:
        if callable(getattr(client, name, None)):
            logger.debug("Dhan client has %s (unused; paper-only system)", name)


def _now_ist() -> datetime:
    return datetime.now(IST)


class _RateLimiter:
    """Simple min-interval throttle for quote API calls."""

    def __init__(self, min_interval: float = QUOTE_MIN_INTERVAL_SEC):
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last = 0.0
        self.call_count = 0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last = time.monotonic()
            self.call_count += 1


class DhanReadOnlyAdapter:
    """Thin read-only wrapper over official dhanhq SDK market-data methods.

    Does not define place_order / modify_order / cancel_order (or any execution API).
    """

    def __init__(self, settings: Settings, master: SecurityMaster | None = None):
        if not settings.dhan_configured:
            raise RuntimeError("Dhan credentials not configured")
        self.settings = settings
        self._client = self._build_client(settings.dhan_client_id, settings.dhan_access_token)
        _assert_no_order_surface(self._client)
        self._master = master
        self._selected_expiry: date | None = None
        self._quote_limiter = _RateLimiter(QUOTE_MIN_INTERVAL_SEC)
        self._cache: dict[str, Any] = {}
        self._cache_ts: dict[str, float] = {}
        # index quote cache populated by batch
        self._index_ltp: dict[str, float | None] = {}
        self._index_ltp_ts: float = 0.0

    @staticmethod
    def _build_client(client_id: str, access_token: str) -> Any:
        try:
            from dhanhq import DhanContext, dhanhq  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "dhanhq package not installed. Add dhanhq to requirements and pip install."
            ) from exc
        try:
            return dhanhq(DhanContext(client_id, access_token))
        except TypeError:
            return dhanhq(client_id, access_token)

    def _cache_get(self, key: str, ttl: float) -> Any | None:
        cache = getattr(self, "_cache", None)
        cache_ts = getattr(self, "_cache_ts", None)
        if not isinstance(cache, dict) or not isinstance(cache_ts, dict):
            return None
        ts = cache_ts.get(key)
        if ts is None:
            return None
        if time.monotonic() - ts > ttl:
            return None
        return cache.get(key)

    def _cache_set(self, key: str, value: Any) -> None:
        if not hasattr(self, "_cache") or not isinstance(self._cache, dict):
            self._cache = {}
        if not hasattr(self, "_cache_ts") or not isinstance(self._cache_ts, dict):
            self._cache_ts = {}
        self._cache[key] = value
        self._cache_ts[key] = time.monotonic()

    def get_security_master(self, *, refresh: bool = False) -> SecurityMaster:
        if self._master is not None and not refresh:
            return self._master
        cached = self._cache_get("security_master", ttl=24 * 3600)
        if cached is not None and not refresh:
            self._master = cached
            return self._master
        self._master = load_security_master(use_network=True)
        self._cache_set("security_master", self._master)
        return self._master

    def _extract_ltp(self, node: dict[str, Any]) -> float | None:
        """Live LTP only — never substitute previous close / last_close."""
        return _first_float(node, _LTP_KEYS)

    def _extract_oi(self, node: dict[str, Any]) -> int | None:
        """Current OI only — never previous_oi."""
        return _first_int(node, _OI_KEYS)

    def _provider_timestamp(self, node: dict[str, Any], retrieved: datetime) -> datetime:
        """Prefer provider timestamp when parseable; always timezone-aware."""
        for key in ("timestamp", "last_trade_time", "ltt", "update_time", "ts"):
            raw = node.get(key)
            if raw is None or raw == "":
                continue
            if isinstance(raw, datetime):
                dt = raw
            elif isinstance(raw, (int, float)):
                val = float(raw)
                if val > 1e12:
                    val /= 1000.0
                try:
                    dt = datetime.fromtimestamp(val, tz=IST)
                except (OSError, OverflowError, ValueError):
                    continue
            else:
                try:
                    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                except ValueError:
                    continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=IST)
            else:
                dt = dt.astimezone(IST)
            return dt
        return retrieved

    def _batch_quote_request(
        self,
        payload: dict[str, list[Any]],
        *,
        throttle: bool = True,
    ) -> dict[str, Any]:
        """Single multi-segment quote request with throttle. Returns data dict or {}."""
        if not payload:
            return {}
        method = getattr(self._client, "quote_data", None) or getattr(self._client, "ohlc_data", None) or getattr(
            self._client, "ticker_data", None
        )
        if not callable(method):
            return {}
        if throttle:
            self._quote_limiter.wait()
        try:
            resp = method(payload)
            data = resp.get("data", resp) if isinstance(resp, dict) else None
            return data if isinstance(data, dict) else {}
        except Exception as exc:  # noqa: BLE001
            logger.info("batch quote failed: %s", exc)
            return {}

    def _refresh_index_quotes(self) -> None:
        """Batch NIFTY / BankNifty / VIX in one request when possible."""
        now = time.monotonic()
        # Reuse in-memory batch for the quote min-interval window
        if self._index_ltp and (now - self._index_ltp_ts) < max(QUOTE_MIN_INTERVAL_SEC, 0.05):
            return
        data = self._batch_quote_request(
            {SEGMENT_IDX_I: [NIFTY_UNDERLYING_ID, BANKNIFTY_UNDERLYING_ID, 21]},
            throttle=True,
        )
        seg = data.get(SEGMENT_IDX_I) or {}
        out: dict[str, float | None] = {
            str(NIFTY_UNDERLYING_ID): None,
            str(BANKNIFTY_UNDERLYING_ID): None,
            "21": None,
        }
        if isinstance(seg, dict):
            for sid in out:
                node = seg.get(sid)
                if node is None and sid.isdigit():
                    node = seg.get(int(sid))
                if isinstance(node, dict):
                    out[sid] = self._extract_ltp(node)
        self._index_ltp = out
        self._index_ltp_ts = time.monotonic()

    def get_nifty_spot(self) -> float | None:
        self._refresh_index_quotes()
        return self._index_ltp.get(str(NIFTY_UNDERLYING_ID))

    def get_banknifty_spot(self) -> float | None:
        self._refresh_index_quotes()
        return self._index_ltp.get(str(BANKNIFTY_UNDERLYING_ID))

    def get_india_vix(self) -> float | None:
        self._refresh_index_quotes()
        return self._index_ltp.get("21")

    def _expiry_list(self, underlying_id: int = NIFTY_UNDERLYING_ID) -> list[date]:
        """Official v2: expiry_list — cached for session/day."""
        key = f"expiry:{underlying_id}:{date.today().isoformat()}"
        cached = self._cache_get(key, EXPIRY_TTL_SEC)
        if cached is not None:
            return list(cached)
        method = getattr(self._client, "expiry_list", None)
        if not callable(method):
            return []
        try:
            resp = method(underlying_id, SEGMENT_IDX_I)
        except Exception as exc:  # noqa: BLE001
            logger.info("expiry_list failed: %s", exc)
            return []
        expiries = _parse_expiry_list_response(resp)
        self._cache_set(key, expiries)
        return expiries

    def _choose_nearest_non_expired(self, expiries: list[date], *, as_of: date | None = None) -> date | None:
        today = as_of or date.today()
        future = sorted(e for e in expiries if e is not None and e >= today)
        return future[0] if future else None

    def get_option_chain(self, underlying_id: int = NIFTY_UNDERLYING_ID) -> list[OptionQuote]:
        """Official v2 flow with cache TTL >= 3s and retrieval timestamps."""
        cache_key = f"chain:{underlying_id}"
        cached = self._cache_get(cache_key, OPTION_CHAIN_TTL_SEC)
        if cached is not None:
            return list(cached)

        client = self._client
        method = getattr(client, "option_chain", None)
        if not callable(method):
            logger.info("dhanhq.option_chain not available in this SDK version")
            return []

        expiries = self._expiry_list(underlying_id)
        selected = self._choose_nearest_non_expired(expiries)
        if selected is None:
            logger.info("No non-expired option expiry available for underlying %s", underlying_id)
            return []
        self._selected_expiry = selected
        expiry_iso = selected.isoformat()
        retrieved = _now_ist()

        try:
            resp = method(underlying_id, SEGMENT_IDX_I, expiry_iso)
            quotes = _parse_option_chain_response(
                resp,
                fallback_expiry=selected,
                retrieved_at=retrieved,
                extract_ltp=self._extract_ltp,
                extract_oi=self._extract_oi,
                provider_ts=self._provider_timestamp,
            )
            try:
                master = self.get_security_master()
                for quote in quotes:
                    instrument = master.by_security_id(quote.security_id)
                    if instrument is None:
                        continue
                    if quote.lot_size is None or quote.lot_size <= 0:
                        quote.lot_size = instrument.lot_size
                    if not quote.symbol:
                        quote.symbol = instrument.symbol
                    if instrument.expiry is not None:
                        quote.expiry = instrument.expiry
            except Exception as exc:  # noqa: BLE001
                logger.info("option-chain security-master enrichment failed: %s", exc)
            self._cache_set(cache_key, quotes)
            return list(quotes)
        except Exception as exc:  # noqa: BLE001
            logger.info("option_chain failed: %s", exc)
            return []

    def get_quote(self, security_id: str) -> OptionQuote | None:
        client = self._client
        method = getattr(client, "quote_data", None) or getattr(client, "ohlc_data", None)
        if not callable(method):
            return None
        retrieved = _now_ist()
        try:
            self._quote_limiter.wait()
            resp = method(
                {
                    SEGMENT_NSE_FNO: [
                        int(security_id) if str(security_id).isdigit() else security_id
                    ]
                }
            )
            data = resp.get("data", resp) if isinstance(resp, dict) else None
            if not isinstance(data, dict):
                return None
            node = (data.get(SEGMENT_NSE_FNO) or {}).get(str(security_id))
            if not isinstance(node, dict):
                for seg in data.values():
                    if isinstance(seg, dict) and str(security_id) in seg:
                        node = seg[str(security_id)]
                        break
                if not isinstance(node, dict):
                    return None
            bid, ask, bid_qty, ask_qty = normalize_quote_depth(node)
            ltp = self._extract_ltp(node)  # no close substitution
            master = self.get_security_master()
            inst = master.by_security_id(str(security_id))
            return OptionQuote(
                security_id=str(security_id),
                symbol=inst.symbol if inst else str(security_id),
                option_type=(inst.option_type or "CE") if inst else "CE",
                strike=inst.strike if inst and inst.strike is not None else 0.0,
                expiry=inst.expiry if inst and inst.expiry else date.today(),
                bid=bid,
                ask=ask,
                ltp=ltp,
                oi=self._extract_oi(node),
                volume=_first_int(node, ("volume", "vol", "total_volume")),
                iv=_first_float(node, ("iv", "implied_volatility")),
                delta=_first_float(node, ("delta",)),
                lot_size=inst.lot_size if inst else None,
                top_bid_qty=bid_qty,
                top_ask_qty=ask_qty,
                timestamp=self._provider_timestamp(node, retrieved),
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("quote failed for %s: %s", security_id, exc)
            return None

    def batch_quote(
        self,
        security_ids: list[str | int],
        *,
        segment: str = SEGMENT_NSE_EQ,
    ) -> dict[str, dict[str, Any]]:
        """Batch quote via quote_data/ohlc_data. Returns {} on failure (fail closed)."""
        if not security_ids:
            return {}
        ids: list[Any] = []
        for sid in security_ids:
            s = str(sid)
            ids.append(int(s) if s.isdigit() else s)
        data = self._batch_quote_request({segment: ids}, throttle=True)
        seg = data.get(segment) or {}
        if not isinstance(seg, dict):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for k, node in seg.items():
            if isinstance(node, dict):
                out[str(k)] = node
        return out

    def get_breadth_advance_pct(self) -> float | None:
        """Batch-quote resolved NIFTY50 constituents; advance % where change available.

        Returns None on any material failure (fail closed — never fabricate).
        Does not use previous_close as a substitute for last_price.
        """
        try:
            from src.data.constituents import load_nifty50_constituents

            symbols, _src = load_nifty50_constituents(use_network=False)
            if not symbols:
                return None
            master = self.get_security_master()
            id_map: dict[str, str] = {}
            for sym in symbols:
                inst = _resolve_equity(master, sym)
                if inst is not None:
                    id_map[inst.security_id] = sym
            if len(id_map) < max(10, len(symbols) // 4):
                return None
            quotes = self.batch_quote(list(id_map.keys()), segment=SEGMENT_NSE_EQ)
            if not quotes:
                return None
            advances = 0
            counted = 0
            for sid, node in quotes.items():
                last = self._extract_ltp(node)
                chg = _first_float(node, ("net_change", "change", "price_change"))
                if chg is not None:
                    counted += 1
                    if chg > 0:
                        advances += 1
                elif last is not None:
                    # Prefer explicit previous_close field only for change comparison,
                    # never as a stand-in for missing LTP.
                    prev = _first_float(
                        node,
                        ("previous_close_price", "prev_close", "previous_close"),
                    )
                    if prev is not None and prev > 0:
                        counted += 1
                        if last > prev:
                            advances += 1
            if counted < max(10, len(id_map) // 4):
                return None
            return (advances / counted) * 100.0
        except Exception as exc:  # noqa: BLE001
            logger.info("breadth computation failed: %s", exc)
            return None

    def get_nearest_nifty_futidx(self) -> Instrument | None:
        """Resolve nearest non-expired NIFTY FUTIDX from security master."""
        try:
            master = self.get_security_master()
            today = date.today()
            futs = [
                i
                for i in master.instruments
                if i.underlying.upper() in {"NIFTY", "NIFTY 50", "NIFTY50"}
                and i.instrument_type.upper() in {"FUTIDX", "FUT", "FUTURES", "FUTSTK"}
                and (i.expiry is None or i.expiry >= today)
            ]
            preferred = [i for i in futs if i.instrument_type.upper() == "FUTIDX"]
            pool = preferred or futs
            if not pool:
                return None
            pool.sort(key=lambda i: i.expiry or date.max)
            return pool[0]
        except Exception as exc:  # noqa: BLE001
            logger.info("nearest NIFTY FUTIDX resolve failed: %s", exc)
            return None

    def get_futures_basis_pct(self) -> float | None:
        """(fut - spot) / spot * 100. None on failure (fail closed).

        Spot + futures are resolved via batched index/FNO quotes when possible.
        """
        try:
            spot = self.get_nifty_spot()
            if spot is None or spot <= 0:
                return None
            fut_inst = self.get_nearest_nifty_futidx()
            if fut_inst is None:
                return None
            seg = fut_inst.exchange_segment or SEGMENT_NSE_FNO
            quotes = self.batch_quote([fut_inst.security_id], segment=seg)
            node = quotes.get(str(fut_inst.security_id))
            fut_px = self._extract_ltp(node) if isinstance(node, dict) else None
            if fut_px is None and seg != SEGMENT_NSE_FNO:
                quotes = self.batch_quote([fut_inst.security_id], segment=SEGMENT_NSE_FNO)
                node = quotes.get(str(fut_inst.security_id))
                fut_px = self._extract_ltp(node) if isinstance(node, dict) else None
            if fut_px is None or fut_px <= 0:
                return None
            return ((fut_px - spot) / spot) * 100.0
        except Exception as exc:  # noqa: BLE001
            logger.info("futures basis failed: %s", exc)
            return None

    def get_historical_candles(
        self,
        security_id: str,
        *,
        interval_minutes: int = 1,
        days: int = 5,
    ) -> list[dict[str, Any]]:
        cache_key = f"candles:{security_id}:{interval_minutes}:{days}"
        cached = self._cache_get(cache_key, CANDLES_TTL_SEC)
        if cached is not None:
            return list(cached)

        client = self._client
        method = getattr(client, "intraday_minute_data", None) or getattr(
            client, "intraday_history", None
        )
        if not callable(method):
            return []
        to_dt = datetime.now(IST)
        from_dt = to_dt - timedelta(days=days)
        is_index = str(security_id) in {str(NIFTY_UNDERLYING_ID), str(BANKNIFTY_UNDERLYING_ID)}
        try:
            resp = method(
                security_id,
                SEGMENT_IDX_I if is_index else SEGMENT_NSE_FNO,
                "INDEX" if is_index else "OPTIDX",
                from_dt.strftime("%Y-%m-%d"),
                to_dt.strftime("%Y-%m-%d"),
                interval=interval_minutes,
                oi=not is_index,
            )
            candles = _parse_candles(resp)
            self._cache_set(cache_key, candles)
            return list(candles)
        except Exception as exc:  # noqa: BLE001
            logger.info("historical candles failed: %s", exc)
            return []

    def get_expired_options_history(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Best-effort expired options API; normalizes columnar data.ce/data.pe into rows."""
        method = getattr(self._client, "expired_options_data", None) or getattr(
            self._client, "historical_data", None
        )
        if not callable(method):
            return []
        try:
            resp = method(*args, **kwargs)
            return normalize_expired_options_response(resp)
        except Exception as exc:  # noqa: BLE001
            logger.info("expired options history unavailable: %s", exc)
            return []


# ---- Pure helpers (unit-tested offline) ------------------------------------


def _resolve_equity(master: SecurityMaster, symbol: str) -> Instrument | None:
    sym = symbol.upper()
    for inst in master.instruments:
        if inst.instrument_type.upper() in {"EQUITY", "EQ", "ES"} or (
            inst.option_type is None and inst.strike is None and inst.expiry is None
        ):
            if inst.symbol.upper() == sym or inst.underlying.upper() == sym:
                if "NSE" in (inst.exchange_segment or SEGMENT_NSE_EQ).upper() or inst.exchange_segment in {
                    "",
                    SEGMENT_NSE_EQ,
                    "EQ",
                }:
                    return inst
    for inst in master.instruments:
        if inst.symbol.upper() == sym:
            return inst
    return None


def _first_float(node: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for k in keys:
        if k in node and node[k] is not None:
            try:
                return float(node[k])
            except (TypeError, ValueError):
                continue
    return None


def _first_int(node: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for k in keys:
        if k in node and node[k] is not None:
            try:
                return int(float(node[k]))
            except (TypeError, ValueError):
                continue
    return None


def normalize_quote_depth(node: dict[str, Any]) -> tuple[float | None, float | None, int | None, int | None]:
    """Normalize official quote payload top-of-book bid/ask and quantities."""
    bid = _first_float(node, ("top_bid_price", "best_bid", "bid", "buy_price"))
    ask = _first_float(node, ("top_ask_price", "best_ask", "ask", "sell_price"))
    bid_qty = _first_int(node, ("top_bid_quantity", "top_bid_qty", "bid_qty", "best_bid_qty"))
    ask_qty = _first_int(node, ("top_ask_quantity", "top_ask_qty", "ask_qty", "best_ask_qty"))

    depth = node.get("depth") or node.get("market_depth") or {}
    if isinstance(depth, dict):
        buys = depth.get("buy") or depth.get("bids") or []
        sells = depth.get("sell") or depth.get("asks") or []
        if isinstance(buys, list) and buys:
            top_buy = buys[0] if isinstance(buys[0], dict) else {}
            if bid is None:
                bid = _first_float(top_buy, ("price", "bid", "top_bid_price"))
            if bid_qty is None:
                bid_qty = _first_int(top_buy, ("quantity", "qty", "bid_qty"))
        if isinstance(sells, list) and sells:
            top_sell = sells[0] if isinstance(sells[0], dict) else {}
            if ask is None:
                ask = _first_float(top_sell, ("price", "ask", "top_ask_price"))
            if ask_qty is None:
                ask_qty = _first_int(top_sell, ("quantity", "qty", "ask_qty"))
    return bid, ask, bid_qty, ask_qty


def _parse_candles(resp: Any) -> list[dict[str, Any]]:
    if not isinstance(resp, dict):
        return []
    data = resp.get("data") or resp
    if isinstance(data, list):
        return [c for c in data if isinstance(c, dict)]
    if isinstance(data, dict) and "close" in data:
        closes = data.get("close") or []
        n = len(closes)
        out = []
        for i in range(n):
            out.append(
                {
                    "open": float((data.get("open") or [0] * n)[i]),
                    "high": float((data.get("high") or [0] * n)[i]),
                    "low": float((data.get("low") or [0] * n)[i]),
                    "close": float(closes[i]),
                    "volume": float((data.get("volume") or [0] * n)[i]),
                    "timestamp": (data.get("start_Time") or data.get("timestamp") or [None] * n)[i],
                }
            )
        return out
    return []


def _parse_expiry_list_response(resp: Any) -> list[date]:
    if not isinstance(resp, dict):
        return []
    data = resp.get("data") or resp
    raw_list: list[Any]
    if isinstance(data, list):
        raw_list = data
    elif isinstance(data, dict):
        raw_list = data.get("data") or data.get("expiry_list") or data.get("expiries") or []
        if not isinstance(raw_list, list):
            raw_list = list(data.values())
    else:
        return []
    out: list[date] = []
    for item in raw_list:
        if isinstance(item, dict):
            exp = _parse_expiry(item.get("expiry") or item.get("expiry_date") or item.get("date"))
        else:
            exp = _parse_expiry(item)
        if exp is not None:
            out.append(exp)
    return out


def _greeks_from_node(node: dict[str, Any]) -> dict[str, float | None]:
    g = node.get("greeks") if isinstance(node.get("greeks"), dict) else {}
    return {
        "delta": _first_float(node, ("delta",)) or _first_float(g, ("delta",)),
        "gamma": _first_float(node, ("gamma",)) or _first_float(g, ("gamma",)),
        "theta": _first_float(node, ("theta",)) or _first_float(g, ("theta",)),
        "vega": _first_float(node, ("vega",)) or _first_float(g, ("vega",)),
    }


def _side_node_to_quote(
    node: dict[str, Any],
    *,
    opt_type: str,
    strike: float,
    expiry: date,
    retrieved_at: datetime | None = None,
    extract_ltp=None,
    extract_oi=None,
    provider_ts=None,
) -> OptionQuote | None:
    sid = node.get("security_id") or node.get("securityId") or node.get("sem_smst_security_id")
    if sid is None or sid == "":
        return None
    bid, ask, bid_qty, ask_qty = normalize_quote_depth(node)
    if bid is None:
        bid = _first_float(node, ("top_bid_price", "bid", "best_bid"))
    if ask is None:
        ask = _first_float(node, ("top_ask_price", "ask", "best_ask"))
    greeks = _greeks_from_node(node)
    retrieved = retrieved_at or _now_ist()
    if extract_ltp is not None:
        ltp = extract_ltp(node)
    else:
        ltp = _first_float(node, _LTP_KEYS)
    if extract_oi is not None:
        oi = extract_oi(node)
    else:
        oi = _first_int(node, _OI_KEYS)
    if provider_ts is not None:
        ts = provider_ts(node, retrieved)
    else:
        ts = retrieved
    return OptionQuote(
        security_id=str(sid),
        symbol=str(node.get("symbol") or node.get("trading_symbol") or f"NIFTY-{strike}-{opt_type}"),
        option_type=opt_type,
        strike=strike,
        expiry=expiry,
        bid=bid,
        ask=ask,
        ltp=ltp,
        oi=oi,
        volume=_first_int(node, ("volume", "vol", "total_volume")),
        iv=_first_float(node, ("implied_volatility", "iv", "IV")),
        delta=greeks["delta"],
        gamma=greeks["gamma"],
        theta=greeks["theta"],
        vega=greeks["vega"],
        lot_size=_first_int(node, ("lot_size", "lotsize")),
        top_bid_qty=bid_qty or _first_int(node, ("top_bid_quantity", "top_bid_qty", "bid_qty")),
        top_ask_qty=ask_qty or _first_int(node, ("top_ask_quantity", "top_ask_qty", "ask_qty")),
        timestamp=ts,
    )


def _parse_option_chain_response(
    resp: Any,
    fallback_expiry: date,
    *,
    retrieved_at: datetime | None = None,
    extract_ltp=None,
    extract_oi=None,
    provider_ts=None,
) -> list[OptionQuote]:
    """Parse official v2 shape and a few legacy shapes. Never invent missing fields."""
    quotes: list[OptionQuote] = []
    if not isinstance(resp, dict):
        return quotes
    data = resp.get("data") if isinstance(resp.get("data"), (dict, list)) else resp
    retrieved = retrieved_at or _now_ist()
    kw = dict(
        retrieved_at=retrieved,
        extract_ltp=extract_ltp,
        extract_oi=extract_oi,
        provider_ts=provider_ts,
    )

    if isinstance(data, dict) and isinstance(data.get("oc"), dict):
        exp = _parse_expiry(data.get("expiry") or data.get("expiry_date")) or fallback_expiry
        for strike_s, sides in data["oc"].items():
            if not isinstance(sides, dict):
                continue
            try:
                strike = float(strike_s)
            except (TypeError, ValueError):
                strike = float(sides.get("strike") or 0)
            for side_key, opt_type in (("ce", "CE"), ("pe", "PE"), ("CE", "CE"), ("PE", "PE")):
                node = sides.get(side_key)
                if not isinstance(node, dict):
                    continue
                node_exp = _parse_expiry(node.get("expiry")) or exp
                q = _side_node_to_quote(node, opt_type=opt_type, strike=strike, expiry=node_exp, **kw)
                if q is not None:
                    quotes.append(q)
        return quotes

    if isinstance(data, list):
        for row in data:
            if not isinstance(row, dict):
                continue
            exp = _parse_expiry(row.get("expiry") or row.get("expiry_date")) or fallback_expiry
            opt = str(row.get("option_type") or row.get("optionType") or "CE").upper()
            q = _side_node_to_quote(
                row,
                opt_type=opt if opt in {"CE", "PE"} else "CE",
                strike=float(row.get("strike") or row.get("strike_price") or 0),
                expiry=exp,
                **kw,
            )
            if q is not None:
                quotes.append(q)
        return quotes

    if isinstance(data, dict):
        for side_key, opt_type in (("ce", "CE"), ("pe", "PE"), ("CE", "CE"), ("PE", "PE")):
            block = data.get(side_key)
            if not isinstance(block, dict):
                continue
            for strike_s, node in block.items():
                if not isinstance(node, dict):
                    continue
                try:
                    strike = float(strike_s)
                except ValueError:
                    strike = float(node.get("strike") or 0)
                exp = _parse_expiry(node.get("expiry")) or fallback_expiry
                q = _side_node_to_quote(node, opt_type=opt_type, strike=strike, expiry=exp, **kw)
                if q is not None:
                    quotes.append(q)
    return quotes


def normalize_expired_options_response(resp: Any) -> list[dict[str, Any]]:
    """Normalize expired rolling-option response into timestamped row dicts."""
    if not isinstance(resp, dict):
        return []
    data = resp.get("data") if "data" in resp else resp
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if not isinstance(data, dict):
        return []

    rows: list[dict[str, Any]] = []

    def _columnar_to_rows(block: dict[str, Any], side: str) -> list[dict[str, Any]]:
        closes = block.get("close") or block.get("Close")
        if not isinstance(closes, list):
            return []
        n = len(closes)
        ts = block.get("timestamp") or block.get("start_Time") or block.get("time") or [None] * n
        out: list[dict[str, Any]] = []
        for i in range(n):
            out.append(
                {
                    "side": side,
                    "timestamp": ts[i] if i < len(ts) else None,
                    "open": float((block.get("open") or [None] * n)[i])
                    if (block.get("open") or [None] * n)[i] is not None
                    else None,
                    "high": float((block.get("high") or [None] * n)[i])
                    if (block.get("high") or [None] * n)[i] is not None
                    else None,
                    "low": float((block.get("low") or [None] * n)[i])
                    if (block.get("low") or [None] * n)[i] is not None
                    else None,
                    "close": float(closes[i]) if closes[i] is not None else None,
                    "volume": float((block.get("volume") or [0] * n)[i])
                    if i < len(block.get("volume") or [])
                    else None,
                    "oi": int(float((block.get("oi") or block.get("open_interest") or [0] * n)[i]))
                    if i < len(block.get("oi") or block.get("open_interest") or [])
                    else None,
                    "iv": float((block.get("iv") or block.get("implied_volatility") or [None] * n)[i])
                    if i < len(block.get("iv") or block.get("implied_volatility") or [])
                    and (block.get("iv") or block.get("implied_volatility") or [None] * n)[i] is not None
                    else None,
                }
            )
        return out

    for side_key, side in (("ce", "CE"), ("pe", "PE"), ("CE", "CE"), ("PE", "PE")):
        block = data.get(side_key)
        if isinstance(block, dict):
            rows.extend(_columnar_to_rows(block, side))
        elif isinstance(block, list):
            for r in block:
                if isinstance(r, dict):
                    row = dict(r)
                    row.setdefault("side", side)
                    rows.append(row)

    if not rows and "close" in data and isinstance(data.get("close"), list):
        rows.extend(_columnar_to_rows(data, "UNK"))

    return rows


def _parse_expiry(raw: Any) -> date | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    s = str(raw).strip()
    if "T" in s:
        s = s.split("T", 1)[0]
    s = s[:11].strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d%b%Y", "%d-%b-%y", "%d%b%y"):
        try:
            return datetime.strptime(s[:11].strip(), fmt).date()
        except ValueError:
            continue
    return None


def create_market_data_source(settings: Settings) -> MarketDataSource:
    """Factory: fixtures when requested/unconfigured, else read-only Dhan."""
    if settings.use_fixtures or not settings.dhan_configured:
        from src.data.fixtures import FixtureMarketData

        return FixtureMarketData()
    return DhanReadOnlyAdapter(settings)

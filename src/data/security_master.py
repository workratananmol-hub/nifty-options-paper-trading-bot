"""Security master resolution for derivative IDs and lot sizes."""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.request import Request, urlopen

from src.config import DATA_CACHE_DIR, NIFTY_INDEX_NAME

logger = logging.getLogger(__name__)

# Official Dhan compact security master (CSV). Read-only instrument metadata.
DHAN_SECURITY_MASTER_URL = (
    "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"
)

# API segment enums used by Dhan market-data calls
SEGMENT_NSE_EQ = "NSE_EQ"
SEGMENT_NSE_FNO = "NSE_FNO"
SEGMENT_IDX_I = "IDX_I"


@dataclass
class Instrument:
    security_id: str
    symbol: str
    underlying: str
    instrument_type: str  # OPTIDX, FUTIDX, EQUITY, INDEX, ...
    option_type: str | None  # CE/PE
    strike: float | None
    expiry: date | None
    lot_size: int
    exchange_segment: str = SEGMENT_NSE_FNO
    tick_size: float = 0.05


class SecurityMaster:
    """In-memory security master. Never hardcodes expiring contract IDs."""

    def __init__(self, instruments: list[Instrument] | None = None):
        self.instruments: list[Instrument] = instruments or []

    def __len__(self) -> int:
        return len(self.instruments)

    def add(self, inst: Instrument) -> None:
        self.instruments.append(inst)

    def by_security_id(self, security_id: str) -> Instrument | None:
        sid = str(security_id)
        for inst in self.instruments:
            if inst.security_id == sid:
                return inst
        return None

    def nifty_options(
        self,
        *,
        expiry: date | None = None,
        option_type: str | None = None,
    ) -> list[Instrument]:
        out: list[Instrument] = []
        for inst in self.instruments:
            if inst.underlying.upper() not in {NIFTY_INDEX_NAME, "NIFTY 50", "NIFTY50"}:
                continue
            if inst.instrument_type.upper() not in {"OPTIDX", "OPT", "OPTIONS"}:
                # allow symbol containing NIFTY and CE/PE
                if not (inst.option_type and inst.strike is not None):
                    continue
            if expiry and inst.expiry != expiry:
                continue
            if option_type and (inst.option_type or "").upper() != option_type.upper():
                continue
            out.append(inst)
        return out

    def lot_size_for(self, security_id: str, fallback: int = 25) -> int:
        inst = self.by_security_id(security_id)
        if inst and inst.lot_size > 0:
            return inst.lot_size
        # nearest NIFTY option lot as proxy
        opts = self.nifty_options()
        for o in opts:
            if o.lot_size > 0:
                return o.lot_size
        return fallback

    def tick_size_for(self, security_id: str, fallback: float = 0.05) -> float:
        inst = self.by_security_id(security_id)
        if inst and inst.tick_size and inst.tick_size > 0:
            return float(inst.tick_size)
        return fallback

    def nearest_expiries(self, as_of: date | None = None, limit: int = 4) -> list[date]:
        as_of = as_of or date.today()
        expiries = sorted(
            {
                i.expiry
                for i in self.nifty_options()
                if i.expiry is not None and i.expiry >= as_of
            }
        )
        return expiries[:limit]


def normalize_exchange_segment(
    raw: str | None,
    *,
    instrument_type: str = "",
    option_type: str | None = None,
) -> str:
    """Map free-form master segment labels to Dhan API enums."""
    s = (raw or "").strip().upper()
    inst = (instrument_type or "").strip().upper()

    if s in {SEGMENT_NSE_EQ, SEGMENT_NSE_FNO, SEGMENT_IDX_I}:
        return s

    # Common aliases
    if s in {"EQ", "NSE", "NSE_EQM", "E", "CASH", "NSECM", "NSE_CM"}:
        return SEGMENT_NSE_EQ
    if s in {"FO", "FNO", "NSEFO", "NFO", "DERIVATIVE", "DERIVATIVES", "FUTOPT"}:
        return SEGMENT_NSE_FNO
    if s in {"IDX", "INDEX", "I", "NSE_IDX", "IDX_I"}:
        return SEGMENT_IDX_I

    # Infer from instrument type when segment blank/unknown
    if inst in {"INDEX", "IDX"}:
        return SEGMENT_IDX_I
    if inst in {"EQUITY", "EQ", "ES", "STK"}:
        return SEGMENT_NSE_EQ
    if inst in {"OPTIDX", "OPTSTK", "OPT", "OPTIONS", "FUTIDX", "FUTSTK", "FUT", "FUTURES"}:
        return SEGMENT_NSE_FNO
    if option_type:
        return SEGMENT_NSE_FNO

    # Default derivatives-safe for this options research system
    if not s:
        if inst:
            return SEGMENT_NSE_FNO
        return SEGMENT_NSE_FNO
    # Unknown non-empty — keep NSE_FNO for option-like, else EQ if looks equity
    if "EQ" in s:
        return SEGMENT_NSE_EQ
    if "IDX" in s or "INDEX" in s:
        return SEGMENT_IDX_I
    return SEGMENT_NSE_FNO


def parse_tick_size(
    raw: Any,
    default: float = 0.05,
    *,
    instrument_type: str = "",
    underlying: str = "",
) -> float:
    """Parse and normalize Dhan detailed-master tick sizes to rupees.

    Dhan detailed master reports derivative ``TICK_SIZE`` in paise-like units
    (e.g. ``5.0000`` for NIFTY/BANKNIFTY options). NSE contract specs use
    Rs 0.05. Values already in rupees (``0.05``) pass through unchanged.
    """
    if raw is None or raw == "":
        return default
    try:
        v = float(str(raw).replace(",", "").strip())
    except (TypeError, ValueError):
        return default
    if v <= 0 or v > 100:
        return default

    inst = (instrument_type or "").strip().upper()
    und = (underlying or "").strip().upper()
    is_derivative = inst in {
        "OPTIDX",
        "OPTSTK",
        "OPT",
        "OPTIONS",
        "FUTIDX",
        "FUTSTK",
        "FUT",
        "FUTURES",
    } or any(tok in und for tok in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"))

    # Dhan feed: 5.0000 (paise units) → Rs 0.05. Rupee ticks stay < 1.0.
    if is_derivative and v >= 1.0:
        v = v / 100.0

    if v <= 0 or v > 10:
        return default
    return v


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d/%m/%Y", "%Y%m%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _f(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(str(raw).replace(",", ""))
    except ValueError:
        return None


def _i(raw: Any, default: int = 0) -> int:
    try:
        return int(float(str(raw).replace(",", "")))
    except (TypeError, ValueError):
        return default


def parse_security_master_csv(text: str) -> list[Instrument]:
    reader = csv.DictReader(io.StringIO(text))
    instruments: list[Instrument] = []
    for row in reader:
        # Dhan detailed master column names vary slightly; be defensive.
        lower = {k.lower().strip(): v for k, v in row.items() if k}
        sid = (
            lower.get("security_id")
            or lower.get("sem_smst_security_id")
            or lower.get("securityid")
            or ""
        ).strip()
        if not sid:
            continue
        symbol = (
            lower.get("display_name")
            or lower.get("symbol_name")
            or lower.get("trading_symbol")
            or lower.get("sem_trading_symbol")
            or ""
        ).strip()
        underlying = (
            lower.get("underlying_symbol")
            or lower.get("underlyingsymbol")
            or lower.get("sem_exm_exch_id")
            or lower.get("symbol_name")
            or ""
        ).strip().upper()
        # Prefer explicit underlying for NIFTY family
        und = lower.get("sm_symbol_name") or lower.get("underlying_symbol") or underlying
        und = str(und).upper()
        inst_type = (
            lower.get("instrument_type")
            or lower.get("instrumenttype")
            or lower.get("sem_instrument_name")
            or ""
        ).strip().upper()
        opt = (
            lower.get("option_type")
            or lower.get("optiontype")
            or lower.get("sem_option_type")
            or ""
        ).strip().upper() or None
        if opt in {"XX", "NA", "-"}:
            opt = None
        strike = _f(lower.get("strike_price") or lower.get("strike") or lower.get("sem_strike_price"))
        expiry = _parse_date(
            lower.get("expiry_date")
            or lower.get("expiry")
            or lower.get("sm_expiry_date")
            or lower.get("sem_expiry_date")
        )
        lot = _i(lower.get("lot_size") or lower.get("lotsize") or lower.get("sem_lot_units"), 0)
        exch_raw = (
            lower.get("exchange_segment")
            or lower.get("segment")
            or lower.get("sem_segment")
            or lower.get("sem_exm_exch_id")
            or ""
        )
        exch = normalize_exchange_segment(
            str(exch_raw).strip() if exch_raw else None,
            instrument_type=inst_type or ("OPTIDX" if opt else ""),
            option_type=opt,
        )
        tick = parse_tick_size(
            lower.get("tick_size")
            or lower.get("ticksize")
            or lower.get("sem_tick_size")
            or lower.get("price_tick"),
            instrument_type=inst_type or ("OPTIDX" if opt else ""),
            underlying=und if und else underlying,
        )
        instruments.append(
            Instrument(
                security_id=str(sid),
                symbol=symbol or f"{und}-{strike}-{opt}",
                underlying=und if und else underlying,
                instrument_type=inst_type or ("OPTIDX" if opt else "UNKNOWN"),
                option_type=opt,
                strike=strike,
                expiry=expiry,
                lot_size=lot if lot > 0 else 0,
                exchange_segment=exch,
                tick_size=tick,
            )
        )
    return instruments


def load_security_master_from_path(path: Path) -> SecurityMaster:
    text = path.read_text(encoding="utf-8", errors="replace")
    return SecurityMaster(parse_security_master_csv(text))


def load_security_master(
    *,
    use_network: bool = False,
    path: Path | None = None,
    fixture_instruments: Iterable[Instrument] | None = None,
) -> SecurityMaster:
    if fixture_instruments is not None:
        return SecurityMaster(list(fixture_instruments))
    if path and path.exists():
        return load_security_master_from_path(path)

    cache = DATA_CACHE_DIR / "security_master.csv"
    if use_network:
        try:
            req = Request(DHAN_SECURITY_MASTER_URL, headers={"User-Agent": "trading-bot-research/1.0"})
            with urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(text, encoding="utf-8")
            return SecurityMaster(parse_security_master_csv(text))
        except Exception as exc:  # noqa: BLE001 — network optional
            logger.info("Security master download failed: %s", exc)

    if cache.exists():
        return load_security_master_from_path(cache)

    return SecurityMaster([])

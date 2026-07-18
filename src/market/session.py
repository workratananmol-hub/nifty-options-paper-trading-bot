"""Indian cash equity / index options session helpers (IST).

NSE F&O holiday calendar is maintained for specific years only.
Years without a maintained calendar fail closed for unattended entry
via ``calendar_status()`` / ``calendar_unknown``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# NSE cash equity regular session
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)

# Years with an explicitly maintained holiday set. Unattended entry on any
# other year must fail closed with calendar_unknown.
MAINTAINED_CALENDAR_YEARS: frozenset[int] = frozenset({2025, 2026})

# Official-source references used to build the holiday sets below
# (document for audit; not fetched at runtime):
# - NSE Circular: "Holidays for the Calendar Year 2025" / "2026"
#   https://www.nseindia.com/resources/exchange-communication-holidays
# - NSE F&O segment follows the same market holidays as cash equity unless
#   a special circular states otherwise (e.g. 15-Jan-2026 special closure).
CALENDAR_SOURCE_NOTES = (
    "NSE exchange holiday circulars for calendar years 2025 and 2026; "
    "includes F&O market holidays and the special 15-Jan-2026 closure. "
    "Years outside MAINTAINED_CALENDAR_YEARS → calendar_unknown."
)


class SessionState(str, Enum):
    PRE_OPEN = "PRE_OPEN"
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    HOLIDAY = "HOLIDAY"
    CALENDAR_UNKNOWN = "CALENDAR_UNKNOWN"


# NSE cash + F&O holidays 2025 (official exchange calendar)
_HOLIDAYS_2025: frozenset[date] = frozenset(
    {
        date(2025, 2, 26),  # Mahashivratri
        date(2025, 3, 14),  # Holi
        date(2025, 3, 31),  # Id-Ul-Fitr (Ramadan Eid)
        date(2025, 4, 10),  # Mahavir Jayanti
        date(2025, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
        date(2025, 4, 18),  # Good Friday
        date(2025, 5, 1),  # Maharashtra Day
        date(2025, 8, 15),  # Independence Day
        date(2025, 8, 27),  # Ganesh Chaturthi
        date(2025, 10, 2),  # Mahatma Gandhi Jayanti
        date(2025, 10, 21),  # Dussehra
        date(2025, 10, 22),  # Diwali Laxmi Pujan
        date(2025, 11, 5),  # Diwali-Balipratipada
        date(2025, 11, 7),  # Prakash Gurpurb Sri Guru Nanak Dev
        date(2025, 12, 25),  # Christmas
        # Republic Day 26-Jan-2025 is Sunday — market already closed
    }
)

# NSE cash + F&O holidays 2026 (official exchange calendar + specials)
_HOLIDAYS_2026: frozenset[date] = frozenset(
    {
        date(2026, 1, 15),  # Special trading holiday / municipal election closure
        date(2026, 1, 26),  # Republic Day
        date(2026, 3, 3),  # Holi
        date(2026, 3, 26),  # Ram Navami
        date(2026, 3, 31),  # Mahavir Jayanti
        date(2026, 4, 3),  # Good Friday
        date(2026, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
        date(2026, 5, 1),  # Maharashtra Day
        date(2026, 5, 28),  # Bakri Id / Eid al-Adha
        date(2026, 6, 26),  # Muharram
        date(2026, 8, 15),  # Independence Day
        date(2026, 9, 14),  # Ganesh Chaturthi
        date(2026, 10, 2),  # Mahatma Gandhi Jayanti
        date(2026, 10, 20),  # Dussehra
        # 08-Nov-2026 is Sunday (already closed). Listed only as the Diwali /
        # Muhurat scheduled-holiday note from the exchange circular set — not
        # a Monday–Friday cash/F&O full-day closure on its own.
        date(2026, 11, 8),  # Diwali / Muhurat scheduled-holiday note (Sunday)
        date(2026, 11, 10),  # Diwali-Balipratipada (NSE FAOP/71777)
        date(2026, 11, 24),  # Guru Nanak Jayanti
        date(2026, 12, 25),  # Christmas
    }
)

_KNOWN_HOLIDAYS: frozenset[date] = _HOLIDAYS_2025 | _HOLIDAYS_2026


def calendar_status(d: date) -> str:
    """Return calendar maintenance status for date ``d``.

    - ``known``: year has a maintained holiday set
    - ``calendar_unknown``: year not maintained — unattended entry must fail closed
    """
    if d.year in MAINTAINED_CALENDAR_YEARS:
        return "known"
    return "calendar_unknown"


def is_nse_holiday(d: date, holidays: set[date] | frozenset[date] | None = None) -> bool:
    """True when ``d`` is in the known holiday set (does not check calendar_unknown)."""
    table = holidays if holidays is not None else _KNOWN_HOLIDAYS
    return d in table


@dataclass
class MarketSession:
    tz: ZoneInfo = IST
    open_time: time = MARKET_OPEN
    close_time: time = MARKET_CLOSE
    holidays: set[date] | None = None
    # When True (default), years without a maintained calendar fail closed
    require_maintained_calendar: bool = True

    def __post_init__(self) -> None:
        if self.holidays is None:
            self.holidays = set(_KNOWN_HOLIDAYS)

    def now(self, when: datetime | None = None) -> datetime:
        if when is None:
            return datetime.now(self.tz)
        if when.tzinfo is None:
            return when.replace(tzinfo=self.tz)
        return when.astimezone(self.tz)

    def is_weekend(self, d: date) -> bool:
        return d.weekday() >= 5

    def is_holiday(self, d: date) -> bool:
        return d in (self.holidays or set())

    def calendar_status_for(self, d: date) -> str:
        if not self.require_maintained_calendar:
            return "known"
        return calendar_status(d)

    def is_trading_day(self, d: date) -> bool:
        if self.calendar_status_for(d) == "calendar_unknown":
            return False
        return not self.is_weekend(d) and not self.is_holiday(d)

    def state(self, when: datetime | None = None) -> SessionState:
        now = self.now(when)
        d = now.date()
        if self.calendar_status_for(d) == "calendar_unknown":
            return SessionState.CALENDAR_UNKNOWN
        if not self.is_trading_day(d):
            return SessionState.HOLIDAY if self.is_holiday(d) else SessionState.CLOSED
        t = now.time()
        if t < self.open_time:
            return SessionState.PRE_OPEN
        if t >= self.close_time:
            return SessionState.CLOSED
        return SessionState.OPEN

    def entry_allowed(self, when: datetime | None = None) -> tuple[bool, str]:
        """Whether unattended new entries may proceed (calendar + session open)."""
        st = self.state(when)
        if st == SessionState.CALENDAR_UNKNOWN:
            return False, "calendar_unknown"
        if st == SessionState.HOLIDAY:
            return False, "holiday"
        if st != SessionState.OPEN:
            return False, f"session_{st.value.lower()}"
        return True, "ok"

    def session_open_dt(self, when: datetime | None = None) -> datetime:
        now = self.now(when)
        return datetime.combine(now.date(), self.open_time, tzinfo=self.tz)

    def session_close_dt(self, when: datetime | None = None) -> datetime:
        now = self.now(when)
        return datetime.combine(now.date(), self.close_time, tzinfo=self.tz)

    def minutes_since_open(self, when: datetime | None = None) -> float:
        now = self.now(when)
        delta = now - self.session_open_dt(now)
        return delta.total_seconds() / 60.0

    def minutes_to_close(self, when: datetime | None = None) -> float:
        now = self.now(when)
        delta = self.session_close_dt(now) - now
        return delta.total_seconds() / 60.0

    def in_entry_window(
        self,
        when: datetime | None = None,
        *,
        start_after_open: int = 20,
        end_before_close: int = 60,
    ) -> bool:
        if self.state(when) != SessionState.OPEN:
            return False
        return (
            self.minutes_since_open(when) >= start_after_open
            and self.minutes_to_close(when) >= end_before_close
        )

    def force_exit_due(
        self, when: datetime | None = None, *, minutes_before_close: int = 20
    ) -> bool:
        st = self.state(when)
        if st == SessionState.CALENDAR_UNKNOWN:
            # Flatten unknown calendar as closed for risk
            return True
        if st != SessionState.OPEN:
            return st in {SessionState.CLOSED, SessionState.HOLIDAY}
        return self.minutes_to_close(when) <= minutes_before_close

    def next_open(self, when: datetime | None = None) -> datetime:
        now = self.now(when)
        candidate = now.date()
        if self.state(now) in {SessionState.PRE_OPEN, SessionState.OPEN}:
            return self.session_open_dt(now)
        d = candidate + timedelta(days=1) if now.time() >= self.close_time else candidate
        for _ in range(21):
            if self.calendar_status_for(d) == "calendar_unknown":
                d += timedelta(days=1)
                continue
            if self.is_trading_day(d):
                if d == candidate and now.time() < self.open_time:
                    return datetime.combine(d, self.open_time, tzinfo=self.tz)
                if d > candidate or (d == candidate and now.time() < self.open_time):
                    return datetime.combine(d, self.open_time, tzinfo=self.tz)
            d += timedelta(days=1)
        return datetime.combine(candidate + timedelta(days=1), self.open_time, tzinfo=self.tz)

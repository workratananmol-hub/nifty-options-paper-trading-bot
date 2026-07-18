"""SQLite durable journal for paper trades and engine state.

Atomic entry (open position + risk state + entry event) and atomic close
(trade insert + clear position + risk state + exit event); WAL + busy timeout;
chronological trade listing; decision/context metadata with retention.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from src.models.types import PaperPosition, PaperTrade

STATE_META_KEY = "risk_state"


class PaperJournal:
    def __init__(self, path: Path, *, decision_retention: int = 2000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.decision_retention = max(100, int(decision_retention))
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    trade_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    exit_time TEXT
                );
                CREATE TABLE IF NOT EXISTS open_position (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    payload TEXT
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                """
            )
            # Best-effort add exit_time column for older DBs
            cols = {r[1] for r in conn.execute("PRAGMA table_info(trades)").fetchall()}
            if "exit_time" not in cols:
                conn.execute("ALTER TABLE trades ADD COLUMN exit_time TEXT")

    def save_trade(self, trade: PaperTrade) -> None:
        """Insert a closed trade. Refuses silent overwrite of existing trade_id."""
        payload = trade.to_dict()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT trade_id FROM trades WHERE trade_id = ?", (trade.trade_id,)
            ).fetchone()
            if existing:
                raise ValueError(f"trade_already_exists:{trade.trade_id}")
            conn.execute(
                "INSERT INTO trades(trade_id, payload, exit_time) VALUES (?, ?, ?)",
                (trade.trade_id, json.dumps(payload), trade.exit_time.isoformat()),
            )
            conn.execute(
                "INSERT INTO events(ts, kind, payload) VALUES (?, ?, ?)",
                (_utc_now_iso(), "trade_closed", json.dumps(payload)),
            )

    def open_position_atomic(
        self,
        pos: PaperPosition,
        risk_state: dict[str, Any],
        *,
        event_payload: dict[str, Any] | None = None,
    ) -> None:
        """Atomically: save open position + risk state + entry event (single transaction)."""
        payload = pos.to_dict()
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO open_position(id, payload) VALUES (1, ?)",
                (json.dumps(payload),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (STATE_META_KEY, json.dumps(risk_state)),
            )
            conn.execute(
                "INSERT INTO events(ts, kind, payload) VALUES (?, ?, ?)",
                (
                    _utc_now_iso(),
                    "entry",
                    json.dumps(event_payload or payload),
                ),
            )

    def close_position_atomic(
        self,
        trade: PaperTrade,
        risk_state: dict[str, Any],
        *,
        event_payload: dict[str, Any] | None = None,
    ) -> None:
        """Atomically: insert trade, clear open position, persist risk state, log exit."""
        payload = trade.to_dict()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT trade_id FROM trades WHERE trade_id = ?", (trade.trade_id,)
            ).fetchone()
            if existing:
                raise ValueError(f"trade_already_exists:{trade.trade_id}")
            conn.execute(
                "INSERT INTO trades(trade_id, payload, exit_time) VALUES (?, ?, ?)",
                (trade.trade_id, json.dumps(payload), trade.exit_time.isoformat()),
            )
            conn.execute("DELETE FROM open_position WHERE id = 1")
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (STATE_META_KEY, json.dumps(risk_state)),
            )
            conn.execute(
                "INSERT INTO events(ts, kind, payload) VALUES (?, ?, ?)",
                (
                    _utc_now_iso(),
                    "exit",
                    json.dumps(event_payload or payload),
                ),
            )

    def list_trades(self) -> list[PaperTrade]:
        """Closed trades ordered chronologically by exit_time (then trade_id)."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT payload, exit_time FROM trades
                ORDER BY
                    CASE WHEN exit_time IS NULL OR exit_time = '' THEN 1 ELSE 0 END,
                    exit_time ASC,
                    trade_id ASC
                """
            ).fetchall()
        out: list[PaperTrade] = []
        for r in rows:
            d = json.loads(r["payload"])
            out.append(_trade_from_dict(d))
        # Stable secondary sort if exit_time missing in payload
        out.sort(key=lambda t: (t.exit_time, t.trade_id))
        return out

    def set_open_position(self, pos: PaperPosition | None) -> None:
        with self._conn() as conn:
            if pos is None:
                conn.execute("DELETE FROM open_position WHERE id = 1")
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO open_position(id, payload) VALUES (1, ?)",
                    (json.dumps(pos.to_dict()),),
                )

    def get_open_position(self) -> PaperPosition | None:
        with self._conn() as conn:
            row = conn.execute("SELECT payload FROM open_position WHERE id = 1").fetchone()
        if not row or not row["payload"]:
            return None
        return _position_from_dict(json.loads(row["payload"]))

    def set_meta(self, key: str, value: Any) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (key, json.dumps(value)),
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        return json.loads(row["value"])

    def log_event(self, kind: str, payload: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO events(ts, kind, payload) VALUES (?, ?, ?)",
                (_utc_now_iso(), kind, json.dumps(payload)),
            )

    def log_decision(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        ts: datetime | None = None,
    ) -> None:
        """Persist timestamped market context / signal / rejection / data-quality metadata.

        Never persists credentials. Bounded retention via decision_retention.
        """
        # Strip any accidental secret-looking keys
        safe = _scrub_secrets(payload)
        when = (ts or datetime.now(timezone.utc)).isoformat()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO decisions(ts, kind, payload) VALUES (?, ?, ?)",
                (when, kind, json.dumps(safe)),
            )
            # Bounded retention: delete oldest beyond limit
            conn.execute(
                """
                DELETE FROM decisions WHERE id NOT IN (
                    SELECT id FROM decisions ORDER BY id DESC LIMIT ?
                )
                """,
                (self.decision_retention,),
            )

    def list_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT ts, kind, payload FROM decisions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "ts": r["ts"],
                    "kind": r["kind"],
                    "payload": json.loads(r["payload"]),
                }
            )
        return out


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _scrub_secrets(payload: dict[str, Any]) -> dict[str, Any]:
    banned = {
        "dhan_access_token",
        "access_token",
        "password",
        "api_key",
        "admin_api_key",
        "secret",
        "token",
        "authorization",
    }
    out: dict[str, Any] = {}
    for k, v in payload.items():
        if str(k).lower() in banned or "token" in str(k).lower() or "secret" in str(k).lower():
            continue
        if isinstance(v, dict):
            out[k] = _scrub_secrets(v)
        else:
            out[k] = v
    return out


def _trade_from_dict(d: dict[str, Any]) -> PaperTrade:
    return PaperTrade(
        trade_id=d["trade_id"],
        security_id=d["security_id"],
        symbol=d["symbol"],
        option_type=d["option_type"],
        strike=float(d["strike"]),
        expiry=d["expiry"],
        direction=d["direction"],
        lots=int(d["lots"]),
        quantity=int(d["quantity"]),
        entry_price=float(d["entry_price"]),
        exit_price=float(d["exit_price"]),
        entry_fees=float(d["entry_fees"]),
        exit_fees=float(d["exit_fees"]),
        slippage_cost=float(d["slippage_cost"]),
        pnl=float(d["pnl"]),
        pnl_pct=float(d["pnl_pct"]),
        entry_time=datetime.fromisoformat(d["entry_time"]),
        exit_time=datetime.fromisoformat(d["exit_time"]),
        exit_reason=d["exit_reason"],
        strategy=d["strategy"],
        lot_size=int(d["lot_size"]),
        mode=d.get("mode", "paper"),
        entry_slippage=float(d.get("entry_slippage") or 0.0),
        exit_slippage=float(d.get("exit_slippage") or 0.0),
    )


def _position_from_dict(d: dict[str, Any]) -> PaperPosition:
    return PaperPosition(
        trade_id=d["trade_id"],
        security_id=d["security_id"],
        symbol=d["symbol"],
        option_type=d["option_type"],
        strike=float(d["strike"]),
        expiry=d["expiry"],
        direction=d["direction"],
        lots=int(d["lots"]),
        quantity=int(d["quantity"]),
        entry_price=float(d["entry_price"]),
        entry_fees=float(d["entry_fees"]),
        entry_time=datetime.fromisoformat(d["entry_time"]),
        stop_price=float(d["stop_price"]),
        target_price=float(d["target_price"]),
        trail_peak=float(d["trail_peak"]),
        strategy=d["strategy"],
        lot_size=int(d["lot_size"]),
        status=d.get("status", "OPEN"),
        unrealized_pnl=float(d.get("unrealized_pnl") or 0.0),
        entry_slippage=float(d.get("entry_slippage") or 0.0),
        tick_size=float(d.get("tick_size") or 0.05),
    )

"""Automatic paper trading engine — never places real broker orders."""

from __future__ import annotations

import copy
import logging
import time
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.config import Settings, load_settings
from src.costs import CostModel
from src.data.dhan_adapter import create_market_data_source
from src.data.fixtures import FixtureMarketData
from src.data.market_context import build_market_context, resolve_context_mode
from src.engine.excel_export import export_ledgers
from src.engine.fills import FillError, simulate_fill
from src.engine.journal import PaperJournal
from src.engine.risk import RiskManager
from src.engine.webhook import post_pnl_webhook
from src.market.session import MarketSession, SessionState
from src.models.types import (
    ExitReason,
    MarketContext,
    OptionQuote,
    PaperPosition,
    PaperTrade,
    SignalAction,
    StrategyResult,
)
from src.strategies import ContractSelector, build_registry

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


class PaperEngine:
    def __init__(self, settings: Settings | None = None, source: Any | None = None):
        self.settings = settings or load_settings()
        if self.settings.trading_mode != "paper":
            raise RuntimeError("PaperEngine refuses non-paper mode")
        self.source = source or create_market_data_source(self.settings)
        self.session = MarketSession()
        self.cost_model = CostModel(slippage_bps=self.settings.risk.slippage_bps)
        self.risk = RiskManager(
            self.settings.risk,
            kill_switch=self.settings.kill_switch,
            cost_model=self.cost_model,
        )
        self.journal = PaperJournal(
            self.settings.sqlite_path,
            decision_retention=self.settings.decision_log_retention,
        )
        self.selector = ContractSelector(risk=self.settings.risk, require_depth=True)
        self.registry = build_registry()
        self.strategy = self.registry.get(self.settings.strategy_name)
        self.latest_signal: dict[str, Any] | None = None
        self.latest_context: MarketContext | None = None
        # Heartbeat / operational status
        self.last_cycle_at: datetime | None = None
        self.last_cycle_error: str | None = None
        self.last_data_source: str = (
            "fixture" if isinstance(self.source, FixtureMarketData) or self.settings.use_fixtures else "dhan"
        )
        self.cycle_count: int = 0
        self._restore_state()

    def _restore_state(self) -> None:
        pos = self.journal.get_open_position()
        if pos:
            self.risk.state.open_positions = 1
        meta_risk = self.journal.get_meta("risk_state")
        if isinstance(meta_risk, dict):
            warnings = self.risk.restore_from_dict(
                meta_risk,
                expected_capital=self.settings.risk.starting_capital,
            )
            for w in warnings:
                self.risk.state.notes.append(w)
                logger.info("risk restore: %s", w)

    def _persist_risk(self) -> None:
        self.journal.set_meta(
            "risk_state",
            self.risk.state.to_dict_with_limits(self.settings.risk.max_daily_loss_pct),
        )

    def set_kill_switch(self, active: bool) -> None:
        self.risk.set_kill_switch(active)
        self._persist_risk()
        self.journal.log_event("kill_switch", {"active": active})

    def _context_kwargs(self) -> dict[str, Any]:
        is_fixture = isinstance(self.source, FixtureMarketData)
        kwargs: dict[str, Any] = {
            "use_global": False if is_fixture else bool(self.settings.use_global_context),
        }
        if is_fixture:
            kwargs["event_risk"] = None
            kwargs["event_risk_note"] = ""
        else:
            kwargs["event_risk"] = bool(self.settings.event_risk)
            kwargs["event_risk_note"] = self.settings.event_risk_note or ""
        return kwargs

    def status(self) -> dict[str, Any]:
        pos = self.journal.get_open_position()
        trades = self.journal.list_trades()
        return {
            "mode": "PAPER ONLY",
            "trading_mode": self.settings.trading_mode,
            "strategy": self.strategy.name,
            "session": self.session.state().value,
            "risk": self.risk.state.to_dict_with_limits(self.settings.risk.max_daily_loss_pct),
            "open_position": pos.to_dict() if pos else None,
            "closed_trades": len(trades),
            "latest_signal": self.latest_signal,
            "fixtures": isinstance(self.source, FixtureMarketData) or self.settings.use_fixtures,
            "dhan_configured": self.settings.dhan_configured,
            "kill_switch": self.risk.state.kill_switch,
            "use_global_context": self.settings.use_global_context,
            "heartbeat": {
                "last_cycle_at": self.last_cycle_at.isoformat() if self.last_cycle_at else None,
                "last_cycle_error": self.last_cycle_error,
                "data_source": self.last_data_source,
                "cycle_count": self.cycle_count,
            },
        }

    def export_ledgers(self) -> dict[str, str]:
        trades = self.journal.list_trades()
        return export_ledgers(
            trades,
            excel_path=self.settings.excel_path,
            csv_path=self.settings.csv_path,
            starting_capital=self.settings.risk.starting_capital,
        )

    def run_forever(self) -> None:
        logger.info("Starting paper engine loop (poll=%ss)", self.settings.engine_poll_seconds)
        while True:
            try:
                self.run_once()
            except Exception:  # noqa: BLE001
                logger.exception("paper cycle failed")
                self.last_cycle_error = "paper_cycle_exception"
            time.sleep(max(1, self.settings.engine_poll_seconds))

    def run_once(self, *, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
        """Single analysis/execution cycle. Safe for tests."""
        now = now or datetime.now(IST)
        if now.tzinfo is None:
            now = now.replace(tzinfo=IST)

        self.cycle_count += 1
        self.last_cycle_at = now
        self.last_cycle_error = None
        self.risk.roll_day(now.date().isoformat())
        result: dict[str, Any] = {"ts": now.isoformat(), "actions": []}

        is_fixture = isinstance(self.source, FixtureMarketData)
        self.last_data_source = "fixture" if is_fixture or self.settings.use_fixtures else "dhan"

        if is_fixture:
            self.source.set_clock(now)

        pos = self.journal.get_open_position()
        session_state = self.session.state(now)
        ctx_mode = resolve_context_mode(
            session_state=session_state,
            has_open_position=pos is not None,
            force=force,
            is_fixture=is_fixture,
        )
        result["context_mode"] = ctx_mode

        try:
            ctx = build_market_context(
                self.source,
                as_of=now,
                mode=ctx_mode,
                open_security_id=pos.security_id if pos else None,
                **self._context_kwargs(),
            )
        except Exception as exc:  # noqa: BLE001
            self.last_cycle_error = str(exc)
            logger.exception("context build failed")
            result["actions"].append({"skip": "context_error", "error": str(exc)})
            self.journal.log_decision(
                "context_error",
                {"error": str(exc), "mode": ctx_mode},
                ts=now,
            )
            return result

        self.latest_context = ctx
        result["context"] = ctx.to_dict()
        self.journal.log_decision(
            "context",
            {
                "mode": ctx_mode,
                "session": session_state.value,
                "meta": ctx.meta,
                "nifty_spot": ctx.nifty_spot,
                "chain_count": len(ctx.option_chain),
                "candle_count": len(ctx.candles),
            },
            ts=now,
        )

        if ctx_mode == "none":
            result["actions"].append({"skip": "market_closed_no_position"})
            return result

        pos = self.journal.get_open_position()
        if pos:
            # Daily risk exit on marked day loss (includes est. exit costs)
            exit_info = self._maybe_exit(pos, ctx, now)
            if exit_info:
                result["actions"].append(exit_info)
                self.export_ledgers()
                return result

        if not force and session_state != SessionState.OPEN and not is_fixture:
            result["actions"].append({"skip": "market_not_open", "state": session_state.value})
            return result

        in_window = self.session.in_entry_window(
            now,
            start_after_open=self.settings.risk.entry_start_minutes_after_open,
            end_before_close=self.settings.risk.entry_end_minutes_before_close,
        )
        if not force and not in_window and not is_fixture:
            result["actions"].append({"skip": "outside_entry_window"})
            return result

        strat_result = self.strategy.evaluate(ctx, self.selector, now=now)
        self.latest_signal = strat_result.to_dict()
        result["strategy"] = strat_result.to_dict()
        self.journal.log_decision(
            "signal",
            {
                "action": strat_result.signal.action.value,
                "direction": strat_result.signal.direction.value,
                "rationale": strat_result.signal.rationale,
                "rejected": strat_result.rejected,
                "rejection_reasons": strat_result.rejection_reasons,
                "selected": strat_result.selected.to_dict() if strat_result.selected else None,
            },
            ts=now,
        )

        if strat_result.signal.action == SignalAction.ENTER and not strat_result.rejected and strat_result.selected:
            entry = self._try_enter(strat_result, now)
            result["actions"].append(entry)
            if not entry.get("entered"):
                self.journal.log_decision(
                    "rejection",
                    {"reasons": entry.get("reasons"), "stage": "entry"},
                    ts=now,
                )
            if entry.get("entered"):
                if is_fixture:
                    for _ in range(3):
                        self.source.advance_premium()
                    pos2 = self.journal.get_open_position()
                    if pos2:
                        ctx2 = build_market_context(
                            self.source,
                            as_of=now,
                            mode="full",
                            **self._context_kwargs(),
                        )
                        exit_info = self._maybe_exit(pos2, ctx2, now)
                        if exit_info:
                            result["actions"].append(exit_info)
                self.export_ledgers()
        else:
            reasons = strat_result.rejection_reasons or [strat_result.signal.rationale]
            result["actions"].append({"entered": False, "reasons": reasons})
            self.journal.log_decision(
                "rejection",
                {"reasons": reasons, "stage": "strategy"},
                ts=now,
            )

        self._persist_risk()
        return result

    def run_fixture_demo(self) -> dict[str, Any]:
        """Deterministic offline cycle via real strategy + selector + risk + exit path.

        Uses isolated fixture journal paths when settings already point there.
        Does NOT use any forced/fabricated round-trip fallback.
        """
        from src.data.fixtures import FixtureMarketData, default_fixture_payload, ensure_fixture_files

        ensure_fixture_files()
        self.source = FixtureMarketData(payload=default_fixture_payload())
        self.last_data_source = "fixture"
        # 10:00 IST: past entry-window open and enough session bars for ADX (fail-closed if missing)
        now = datetime(2026, 3, 10, 10, 0, tzinfo=IST)
        self.source.set_clock(now)
        if self.journal.get_open_position():
            self.journal.set_open_position(None)
            self.risk.state.open_positions = 0

        out = self.run_once(now=now, force=True)

        pos = self.journal.get_open_position()
        if pos:
            for i in range(6):
                self.source.advance_premium()
                t = datetime(2026, 3, 10, 10, min(55, 0 + i * 10), tzinfo=IST)
                self.source.set_clock(t)
                ctx = build_market_context(self.source, as_of=t, mode="full", **self._context_kwargs())
                info = self._maybe_exit(self.journal.get_open_position() or pos, ctx, t)
                if info and info.get("exited"):
                    out["actions"].append(info)
                    break
                if not self.journal.get_open_position():
                    break
        self.export_ledgers()
        out["status"] = self.status()
        out["ledgers"] = {
            "excel": str(self.settings.excel_path),
            "csv": str(self.settings.csv_path),
            "sqlite": str(self.settings.sqlite_path),
        }
        out["forced_round_trip"] = False
        out["fixture_pnl_is_not_evidence"] = True
        return out

    def _tick_for(self, security_id: str) -> float:
        try:
            master = self.source.get_security_master()
            return master.tick_size_for(security_id, self.settings.risk.default_tick_size)
        except Exception:  # noqa: BLE001
            return self.settings.risk.default_tick_size

    def _try_enter(self, strat_result: StrategyResult, now: datetime) -> dict[str, Any]:
        sel = strat_result.selected
        assert sel is not None
        q = sel.quote
        lot_size = q.lot_size or self.source.get_security_master().lot_size_for(
            q.security_id, self.settings.risk.lot_size_fallback
        )
        if not lot_size:
            return {"entered": False, "reasons": ["lot_size_unresolved"]}

        premium = q.ask if q.ask is not None else None
        if premium is None:
            return {"entered": False, "reasons": ["missing_ask"]}

        # Never force one lot when unaffordable — size from equity/cash + depth
        lots = self.risk.size_lots(premium, lot_size, top_ask_qty=q.top_ask_qty)
        if lots <= 0:
            return {"entered": False, "reasons": ["size_zero_unaffordable_or_depth"]}

        ok, reason = self.risk.can_enter(now, premium, lots, lot_size)
        if not ok:
            return {"entered": False, "reasons": [reason]}

        tick = self._tick_for(q.security_id)
        try:
            fill = simulate_fill(
                q,
                side="BUY",
                lots=lots,
                lot_size=lot_size,
                cost_model=self.cost_model,
                now=now,
                max_quote_age_seconds=10_000 if isinstance(self.source, FixtureMarketData) else 120,
                tick_size=tick,
                require_depth=not isinstance(self.source, FixtureMarketData),
            )
        except FillError as exc:
            return {"entered": False, "reasons": [str(exc)]}

        stop = fill.price * (1.0 - self.settings.risk.stop_loss_pct / 100.0)
        target = fill.price * (1.0 + self.settings.risk.target_pct / 100.0)
        stop = self.cost_model.round_to_tick(stop, tick)
        target = self.cost_model.round_to_tick(target, tick)
        trade_id = f"P-{uuid.uuid4().hex[:12]}"
        pos = PaperPosition(
            trade_id=trade_id,
            security_id=q.security_id,
            symbol=q.symbol,
            option_type=q.option_type,
            strike=q.strike,
            expiry=q.expiry.isoformat(),
            direction=strat_result.signal.direction.value,
            lots=lots,
            quantity=fill.quantity,
            entry_price=fill.price,
            entry_fees=fill.fees,
            entry_time=now,
            stop_price=stop,
            target_price=target,
            trail_peak=fill.price,
            strategy=strat_result.signal.strategy,
            lot_size=lot_size,
            entry_slippage=fill.slippage,
            tick_size=tick,
        )
        # Snapshot in-memory risk before mutation so SQLite failure can roll back exactly
        pre_entry_risk = copy.deepcopy(self.risk.state)
        self.risk.on_entry(fill.price * fill.quantity, fill.fees)
        risk_payload = self.risk.state.to_dict_with_limits(self.settings.risk.max_daily_loss_pct)
        try:
            # Atomic: open position + risk state + entry event in one SQLite transaction
            self.journal.open_position_atomic(pos, risk_payload, event_payload=pos.to_dict())
        except Exception as exc:  # noqa: BLE001 — restore exact pre-entry risk, then fail closed
            self.risk.state = pre_entry_risk
            logger.exception("atomic entry failed; in-memory risk restored")
            return {"entered": False, "reasons": [f"atomic_entry_failed:{type(exc).__name__}"]}
        return {"entered": True, "position": pos.to_dict(), "fill": fill.to_dict()}

    def _quote_for_position(self, pos: PaperPosition, ctx: MarketContext) -> OptionQuote | None:
        for q in ctx.option_chain:
            if q.security_id == pos.security_id:
                return q
        if hasattr(self.source, "get_quote"):
            return self.source.get_quote(pos.security_id)
        return None

    def _net_unrealized(self, pos: PaperPosition, mark: float) -> float:
        """MTM net of estimated exit costs (fees + slip model on sell)."""
        exit_fees = self.cost_model.estimate_exit_fees(mark, pos.quantity)
        slip = self.cost_model.slippage_amount(mark, pos.quantity, "SELL")
        return (mark - pos.entry_price) * pos.quantity - pos.entry_fees - exit_fees - slip

    def _maybe_exit(self, pos: PaperPosition, ctx: MarketContext, now: datetime) -> dict[str, Any] | None:
        if self.risk.state.kill_switch:
            q = self._quote_for_position(pos, ctx)
            if q:
                return self._close_position(pos, q, now, ExitReason.KILL_SWITCH)
        if self.session.force_exit_due(
            now, minutes_before_close=self.settings.risk.time_exit_minutes_before_close
        ) and not isinstance(self.source, FixtureMarketData):
            q = self._quote_for_position(pos, ctx)
            if q:
                return self._close_position(pos, q, now, ExitReason.TIME)

        q = self._quote_for_position(pos, ctx)
        if not q or q.bid is None:
            return {"exited": False, "reasons": ["missing_quote_for_exit"]}

        mark = q.bid
        pos.trail_peak = max(pos.trail_peak, mark)
        pos.unrealized_pnl = self._net_unrealized(pos, mark)
        self.journal.set_open_position(pos)

        # Risk exit when marked day loss (realized + open net MTM) breaches daily limit
        if self.risk.marked_day_loss_breached(open_unrealized_net=pos.unrealized_pnl):
            return self._close_position(pos, q, now, ExitReason.RISK)

        if mark <= pos.stop_price:
            return self._close_position(pos, q, now, ExitReason.STOP)
        if mark >= pos.target_price:
            return self._close_position(pos, q, now, ExitReason.TARGET)

        half = pos.entry_price * (1.0 + (self.settings.risk.target_pct / 200.0))
        if pos.trail_peak >= half:
            trail = pos.trail_peak * (1.0 - self.settings.risk.trailing_stop_pct / 100.0)
            trail = self.cost_model.round_to_tick(trail, pos.tick_size)
            if mark <= trail:
                return self._close_position(pos, q, now, ExitReason.TRAIL)
        return None

    def _close_position(
        self, pos: PaperPosition, quote: OptionQuote, now: datetime, reason: ExitReason
    ) -> dict[str, Any]:
        tick = pos.tick_size or self._tick_for(pos.security_id)
        try:
            fill = simulate_fill(
                quote,
                side="SELL",
                lots=pos.lots,
                lot_size=pos.lot_size,
                cost_model=self.cost_model,
                now=now,
                max_quote_age_seconds=10_000 if isinstance(self.source, FixtureMarketData) else 120,
                tick_size=tick,
                require_depth=not isinstance(self.source, FixtureMarketData),
            )
        except FillError as exc:
            return {"exited": False, "reasons": [str(exc)]}

        exit_notional = fill.price * fill.quantity
        entry_notional = pos.entry_price * pos.quantity
        entry_slip = float(pos.entry_slippage or 0.0)
        exit_slip = float(fill.slippage)
        pnl = exit_notional - entry_notional - pos.entry_fees - fill.fees
        pnl_pct = (pnl / entry_notional * 100.0) if entry_notional else 0.0
        trade = PaperTrade(
            trade_id=pos.trade_id,
            security_id=pos.security_id,
            symbol=pos.symbol,
            option_type=pos.option_type,
            strike=pos.strike,
            expiry=pos.expiry,
            direction=pos.direction,
            lots=pos.lots,
            quantity=pos.quantity,
            entry_price=pos.entry_price,
            exit_price=fill.price,
            entry_fees=pos.entry_fees,
            exit_fees=fill.fees,
            slippage_cost=entry_slip + exit_slip,
            entry_slippage=entry_slip,
            exit_slippage=exit_slip,
            pnl=pnl,
            pnl_pct=pnl_pct,
            entry_time=pos.entry_time,
            exit_time=now,
            exit_reason=reason.value,
            strategy=pos.strategy,
            lot_size=pos.lot_size,
            mode="paper",
        )
        self.risk.on_exit(exit_notional, fill.fees, pnl, now)
        risk_payload = self.risk.state.to_dict_with_limits(self.settings.risk.max_daily_loss_pct)
        # Atomic: trade insert + clear position + risk state
        self.journal.close_position_atomic(trade, risk_payload, event_payload=trade.to_dict())
        if self.settings.n8n_pnl_webhook_url:
            post_pnl_webhook(self.settings.n8n_pnl_webhook_url, trade)
        self.export_ledgers()
        return {"exited": True, "trade": trade.to_dict(), "reason": reason.value}

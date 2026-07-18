"""Risk manager for paper engine — fee-aware, equity-based sizing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from src.config import RISK_STATE_VERSION, RiskDefaults
from src.costs import CostModel


@dataclass
class RiskState:
    starting_capital: float
    cash: float
    realized_pnl: float = 0.0
    day_realized_pnl: float = 0.0
    entries_today: int = 0
    consecutive_losses: int = 0
    cooldown_until: datetime | None = None
    session_date: str | None = None
    kill_switch: bool = False
    open_positions: int = 0
    notes: list[str] = field(default_factory=list)
    version: int = RISK_STATE_VERSION

    @property
    def equity(self) -> float:
        """Liquid equity for sizing: cash after settlements (MTM open not included)."""
        return self.cash

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "starting_capital": self.starting_capital,
            "cash": self.cash,
            "realized_pnl": self.realized_pnl,
            "day_realized_pnl": self.day_realized_pnl,
            "entries_today": self.entries_today,
            "consecutive_losses": self.consecutive_losses,
            "cooldown_until": self.cooldown_until.isoformat() if self.cooldown_until else None,
            "session_date": self.session_date,
            "kill_switch": self.kill_switch,
            "open_positions": self.open_positions,
            "equity": self.equity,
            "notes": list(self.notes[-20:]),
            # Daily loss baseline is always starting_capital (documented / explicit)
            "daily_loss_baseline": self.starting_capital,
            "daily_loss_limit": self.starting_capital
            * 0.0,  # filled by manager when serializing via to_dict_with_limits
        }

    def to_dict_with_limits(self, max_daily_loss_pct: float) -> dict:
        d = self.to_dict()
        d["daily_loss_limit"] = self.starting_capital * (max_daily_loss_pct / 100.0)
        return d


class RiskManager:
    def __init__(
        self,
        risk: RiskDefaults,
        kill_switch: bool = False,
        cost_model: CostModel | None = None,
    ):
        self.risk = risk
        self.cost_model = cost_model or CostModel(slippage_bps=risk.slippage_bps)
        self.state = RiskState(
            starting_capital=risk.starting_capital,
            cash=risk.starting_capital,
            kill_switch=kill_switch,
        )

    def daily_loss_limit(self) -> float:
        """Absolute INR day-loss limit from starting_capital baseline (not current equity)."""
        return self.risk.starting_capital * (self.risk.max_daily_loss_pct / 100.0)

    def roll_day(self, session_date: str) -> None:
        if self.state.session_date != session_date:
            self.state.session_date = session_date
            self.state.day_realized_pnl = 0.0
            self.state.entries_today = 0
            # consecutive losses persist across days by design (cooldown still applies)

    def set_kill_switch(self, active: bool) -> None:
        self.state.kill_switch = active

    def marked_day_loss_breached(
        self,
        *,
        open_unrealized_net: float = 0.0,
    ) -> bool:
        """True when realized day PnL + open MTM (net of est. exit costs) <= -daily limit."""
        marked = self.state.day_realized_pnl + open_unrealized_net
        return marked <= -self.daily_loss_limit()

    def can_enter(
        self,
        now: datetime,
        premium_per_unit: float,
        lots: int,
        lot_size: int,
        *,
        estimated_entry_fees: float | None = None,
    ) -> tuple[bool, str]:
        if self.state.kill_switch:
            return False, "kill_switch"
        if self.state.open_positions >= self.risk.max_open_positions:
            return False, "max_open_positions"
        if self.state.entries_today >= self.risk.max_entries_per_day:
            return False, "max_entries_per_day"
        if self.state.day_realized_pnl <= -self.daily_loss_limit():
            return False, "max_daily_loss"
        if self.state.cooldown_until and now < self.state.cooldown_until:
            return False, "consecutive_loss_cooldown"
        if lots <= 0 or lot_size <= 0 or premium_per_unit <= 0:
            return False, "invalid_size"
        notional = premium_per_unit * lots * lot_size
        equity = max(self.state.equity, 0.0)
        max_prem = equity * (self.risk.max_premium_allocation_pct / 100.0)
        if notional > max_prem + 1e-6:
            return False, "max_premium_allocation"
        # Stop-based risk guidance vs current equity
        risk_budget = equity * (self.risk.risk_per_trade_pct / 100.0)
        expected_stop_loss = notional * (self.risk.stop_loss_pct / 100.0)
        if expected_stop_loss > risk_budget * 1.25 + 1e-6:
            return False, "risk_per_trade"
        qty = lots * lot_size
        fees = (
            estimated_entry_fees
            if estimated_entry_fees is not None
            else self.cost_model.estimate_entry_fees(premium_per_unit, qty)
        )
        # Cash must cover premium + estimated entry fees (fee-aware)
        required = notional + fees
        if required > self.state.cash + 1e-6:
            return False, "insufficient_cash"
        return True, "ok"

    def size_lots(
        self,
        premium: float,
        lot_size: int,
        *,
        top_ask_qty: int | None = None,
    ) -> int:
        """Size lots from current liquid equity/cash. Never force 1 lot if unaffordable."""
        if premium <= 0 or lot_size <= 0:
            return 0
        equity = max(self.state.equity, 0.0)
        cash = max(self.state.cash, 0.0)
        if equity <= 0 or cash <= 0:
            return 0
        risk_budget = equity * (self.risk.risk_per_trade_pct / 100.0)
        max_prem = equity * (self.risk.max_premium_allocation_pct / 100.0)
        stop_frac = max(self.risk.stop_loss_pct / 100.0, 0.05)
        max_notional_by_stop = risk_budget / stop_frac
        budget = min(max_notional_by_stop, max_prem, cash)
        per_lot = premium * lot_size
        if per_lot <= 0:
            return 0
        # Fee-aware: reserve estimated entry fees for each candidate size
        raw = int(budget // per_lot)
        # Soft allow 1 lot when it fits cash, max premium, and stop-risk band —
        # never force a lot when unaffordable (cash/fees/depth fail closed to 0).
        if raw <= 0 and per_lot <= max_prem + 1e-6:
            stop_loss_1 = per_lot * stop_frac
            fees_1 = self.cost_model.estimate_entry_fees(premium, lot_size)
            if (
                stop_loss_1 <= risk_budget * 1.25 + 1e-6
                and per_lot + fees_1 <= cash + 1e-6
            ):
                raw = 1
        while raw > 0:
            fees = self.cost_model.estimate_entry_fees(premium, raw * lot_size)
            if per_lot * raw + fees <= cash + 1e-6 and per_lot * raw <= max_prem + 1e-6:
                break
            raw -= 1
        # Depth cap: total selected quantity must be covered by top-book ask qty
        if top_ask_qty is not None and top_ask_qty > 0 and lot_size > 0:
            max_by_depth = int(top_ask_qty // lot_size)
            raw = min(raw, max_by_depth)
        return max(0, min(raw, 10))  # hard cap 10 lots for paper research

    def on_entry(self, premium_notional: float, fees: float) -> None:
        self.state.entries_today += 1
        self.state.open_positions += 1
        self.state.cash -= premium_notional + fees

    def on_exit(self, exit_notional: float, fees: float, pnl: float, now: datetime) -> None:
        self.state.open_positions = max(0, self.state.open_positions - 1)
        self.state.cash += exit_notional - fees
        self.state.realized_pnl += pnl
        self.state.day_realized_pnl += pnl
        if pnl < 0:
            self.state.consecutive_losses += 1
            if self.state.consecutive_losses >= self.risk.consecutive_loss_cooldown:
                self.state.cooldown_until = now + timedelta(minutes=self.risk.cooldown_minutes)
                self.state.notes.append(f"cooldown_until={self.state.cooldown_until.isoformat()}")
        else:
            self.state.consecutive_losses = 0

    def restore_from_dict(
        self,
        data: dict,
        *,
        expected_capital: float | None = None,
    ) -> list[str]:
        """Restore risk state; preserves cash=0 exactly; restores cooldown/notes.

        Returns list of validation warnings (empty if clean).
        """
        warnings: list[str] = []
        if not isinstance(data, dict):
            return ["invalid_risk_state"]
        ver = data.get("version")
        if ver is not None and int(ver) != RISK_STATE_VERSION:
            warnings.append(f"state_version_mismatch:{ver}!={RISK_STATE_VERSION}")
        cap = data.get("starting_capital")
        if expected_capital is not None and cap is not None:
            if abs(float(cap) - float(expected_capital)) > 1e-6:
                warnings.append(
                    f"capital_changed:stored={cap},config={expected_capital}"
                )
                # Keep configured capital as baseline; cash restored from store
                self.state.starting_capital = float(expected_capital)
            else:
                self.state.starting_capital = float(cap)
        elif cap is not None:
            self.state.starting_capital = float(cap)

        # Critical: restore zero cash exactly (do not fall back to starting capital)
        if "cash" in data and data["cash"] is not None:
            self.state.cash = float(data["cash"])
        self.state.realized_pnl = float(data.get("realized_pnl") or 0.0)
        self.state.day_realized_pnl = float(data.get("day_realized_pnl") or 0.0)
        self.state.entries_today = int(data.get("entries_today") or 0)
        self.state.consecutive_losses = int(data.get("consecutive_losses") or 0)
        self.state.session_date = data.get("session_date")
        self.state.kill_switch = bool(data.get("kill_switch") or self.state.kill_switch)
        self.state.open_positions = int(data.get("open_positions") or self.state.open_positions)
        notes = data.get("notes")
        if isinstance(notes, list):
            self.state.notes = [str(n) for n in notes]
        cd = data.get("cooldown_until")
        if cd:
            try:
                self.state.cooldown_until = datetime.fromisoformat(str(cd))
            except ValueError:
                warnings.append("invalid_cooldown_until")
                self.state.cooldown_until = None
        else:
            self.state.cooldown_until = None
        self.state.version = RISK_STATE_VERSION
        return warnings

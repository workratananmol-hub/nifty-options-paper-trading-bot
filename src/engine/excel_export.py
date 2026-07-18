"""Excel + CSV ledger export (atomic where practical)."""

from __future__ import annotations

import csv
import os
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from src.models.types import PaperTrade

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font
except ImportError:  # pragma: no cover
    Workbook = None  # type: ignore
    Font = None  # type: ignore


TRADE_HEADERS = [
    "trade_id",
    "symbol",
    "option_type",
    "strike",
    "expiry",
    "direction",
    "lots",
    "quantity",
    "entry_price",
    "exit_price",
    "entry_fees",
    "exit_fees",
    "slippage_cost",
    "pnl",
    "pnl_pct",
    "entry_time",
    "exit_time",
    "exit_reason",
    "strategy",
    "mode",
]


def export_csv(trades: list[PaperTrade], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="trades_", suffix=".csv", dir=str(path.parent))
    os.close(fd)
    try:
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=TRADE_HEADERS)
            w.writeheader()
            for t in trades:
                row = {h: getattr(t, h) if h != "entry_time" and h != "exit_time" else None for h in TRADE_HEADERS}
                d = t.to_dict()
                for h in TRADE_HEADERS:
                    row[h] = d.get(h)
                w.writerow(row)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path


def export_excel(trades: list[PaperTrade], path: Path, *, starting_capital: float) -> Path:
    if Workbook is None:
        raise RuntimeError("openpyxl is required for Excel export")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws_trades = wb.active
    ws_trades.title = "Trades"
    ws_trades.append(TRADE_HEADERS)
    for t in trades:
        d = t.to_dict()
        ws_trades.append([d.get(h) for h in TRADE_HEADERS])
    if Font:
        for cell in ws_trades[1]:
            cell.font = Font(bold=True)

    # Daily PnL
    daily: dict[str, float] = defaultdict(float)
    daily_count: dict[str, int] = defaultdict(int)
    for t in trades:
        day = t.exit_time.date().isoformat() if isinstance(t.exit_time, datetime) else str(t.exit_time)[:10]
        daily[day] += t.pnl
        daily_count[day] += 1
    ws_daily = wb.create_sheet("Daily PnL")
    ws_daily.append(["date", "trades", "pnl", "cumulative_pnl"])
    cum = 0.0
    for day in sorted(daily.keys()):
        cum += daily[day]
        ws_daily.append([day, daily_count[day], round(daily[day], 2), round(cum, 2)])
    if Font:
        for cell in ws_daily[1]:
            cell.font = Font(bold=True)

    # Summary
    pnls = [t.pnl for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    net = sum(pnls)
    # max drawdown on trade equity curve
    equity = starting_capital
    peak = equity
    max_dd = 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        dd = peak - equity
        max_dd = max(max_dd, dd)

    ws_sum = wb.create_sheet("Summary")
    rows = [
        ("mode", "PAPER ONLY"),
        ("starting_capital", starting_capital),
        ("trades", len(trades)),
        ("net_pnl", round(net, 2)),
        ("win_rate", round(len(wins) / len(trades), 4) if trades else 0.0),
        ("profit_factor", round(pf, 4) if pf != float("inf") else "inf"),
        ("expectancy", round(net / len(trades), 4) if trades else 0.0),
        ("max_drawdown", round(max_dd, 2)),
        ("ending_equity", round(starting_capital + net, 2)),
        ("generated_at", datetime.utcnow().isoformat() + "Z"),
    ]
    ws_sum.append(["metric", "value"])
    for k, v in rows:
        ws_sum.append([k, v])
    if Font:
        for cell in ws_sum[1]:
            cell.font = Font(bold=True)

    fd, tmp = tempfile.mkstemp(prefix="pnl_", suffix=".xlsx", dir=str(path.parent))
    os.close(fd)
    try:
        wb.save(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path


def export_ledgers(
    trades: list[PaperTrade],
    *,
    excel_path: Path,
    csv_path: Path,
    starting_capital: float,
) -> dict[str, str]:
    export_csv(trades, csv_path)
    export_excel(trades, excel_path, starting_capital=starting_capital)
    return {"excel": str(excel_path), "csv": str(csv_path)}

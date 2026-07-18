"""Pytest fixtures — offline only."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Ensure paper mode before any imports that load settings
os.environ["TRADING_MODE"] = "paper"
os.environ["USE_FIXTURES"] = "true"
os.environ.pop("DHAN_ACCESS_TOKEN", None)
os.environ.pop("DHAN_CLIENT_ID", None)


@pytest.fixture()
def tmp_paths(tmp_path: Path) -> dict[str, Path]:
    return {
        "sqlite": tmp_path / "journal.sqlite3",
        "excel": tmp_path / "pnl-ledger.xlsx",
        "csv": tmp_path / "trades.csv",
    }


@pytest.fixture()
def paper_settings(tmp_paths):
    from src.config import RiskDefaults, load_settings
    from dataclasses import replace

    s = load_settings(override={"use_fixtures": True, "trading_mode": "paper"})
    s.sqlite_path = tmp_paths["sqlite"]
    s.excel_path = tmp_paths["excel"]
    s.csv_path = tmp_paths["csv"]
    s.n8n_pnl_webhook_url = ""
    # Fixture e2e uses extra simulated capital to exercise full trade lifecycle;
    # the production paper default remains INR 100,000.
    s.risk = replace(
        s.risk,
        starting_capital=300_000.0,
        max_premium_allocation_pct=8.0,
        risk_per_trade_pct=1.0,
    )
    return s

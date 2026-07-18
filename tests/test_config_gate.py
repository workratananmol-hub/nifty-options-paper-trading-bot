import os
from pathlib import Path

import pytest

from src.config import ConfigError, RiskDefaults, load_settings, PROJECT_ROOT


def test_paper_mode_accepted(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    s = load_settings()
    assert s.trading_mode == "paper"
    assert s.paper_only is True


def test_live_mode_rejected(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    with pytest.raises(ConfigError, match="TRADING_MODE"):
        load_settings()


def test_sim_mode_rejected(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "sim")
    with pytest.raises(ConfigError):
        load_settings()


def test_override_live_rejected(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    with pytest.raises(ConfigError):
        load_settings(override={"trading_mode": "live"})


def test_never_loads_env_example_as_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("TRADING_MODE", "paper")
    # Explicit path to template must be refused
    with pytest.raises(ConfigError, match="template"):
        load_settings(env_file=PROJECT_ROOT / "env.example")
    # Safe defaults still apply when no .env
    s = load_settings()
    assert s.trading_mode == "paper"
    assert s.risk.max_spread_pct == RiskDefaults.max_spread_pct


def test_strict_liquidity_defaults():
    d = RiskDefaults()
    assert d.risk_per_trade_pct == 1.0
    assert d.max_premium_allocation_pct == 8.0
    assert d.max_spread_pct == 2.0
    assert d.min_option_oi == 5000
    assert d.min_option_volume == 500
    assert d.stop_loss_pct == 25.0
    assert d.target_pct == 35.0
    assert d.max_daily_loss_pct == 1.5
    assert d.max_entries_per_day == 2
    assert d.max_open_positions == 1


def test_use_global_and_event_risk_settings(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("USE_GLOBAL_CONTEXT", "true")
    monkeypatch.setenv("EVENT_RISK", "true")
    monkeypatch.setenv("EVENT_RISK_NOTE", "RBI")
    s = load_settings()
    assert s.use_global_context is True
    assert s.event_risk is True
    assert s.event_risk_note == "RBI"

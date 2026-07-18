"""Application configuration with paper-mode hard gate.

Loads process environment and optional local `.env` only.
Never loads `env.example` as a runtime environment file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "output"
LOGS_DIR = OUTPUT_DIR / "logs"
BACKTESTS_DIR = OUTPUT_DIR / "backtests"
DATA_CACHE_DIR = OUTPUT_DIR / "cache"
DATA_DIR = PROJECT_ROOT / "data"
FIXTURES_DIR = Path(__file__).resolve().parent / "data" / "fixtures"
FIXTURE_LOGS_DIR = LOGS_DIR / "fixture"

# Indian market identifiers (index underlyings — stable, not expiring contracts)
NIFTY_UNDERLYING_ID = 13
BANKNIFTY_UNDERLYING_ID = 25
NIFTY_INDEX_NAME = "NIFTY"
BANKNIFTY_INDEX_NAME = "BANKNIFTY"

# State schema version for journal risk_state validation
RISK_STATE_VERSION = 2


class ConfigError(RuntimeError):
    """Raised when configuration is unsafe or invalid."""


@dataclass(frozen=True)
class RiskDefaults:
    # Default paper-research capital. This is simulated money only.
    starting_capital: float = 100_000.0
    risk_per_trade_pct: float = 1.0  # % of current equity for stop-based sizing
    max_premium_allocation_pct: float = 8.0  # max premium notional as % of current equity
    max_entries_per_day: int = 2
    max_daily_loss_pct: float = 1.5  # % of starting_capital baseline (day loss baseline)
    consecutive_loss_cooldown: int = 2  # losses before cooldown
    cooldown_minutes: int = 60
    max_open_positions: int = 1
    stop_loss_pct: float = 25.0  # % of premium
    target_pct: float = 35.0  # % of premium
    trailing_stop_pct: float = 20.0  # activate after +target/2 move
    time_exit_minutes_before_close: int = 20
    entry_start_minutes_after_open: int = 20  # after opening range
    entry_end_minutes_before_close: int = 60
    max_spread_pct: float = 2.0
    min_option_oi: int = 5_000
    min_option_volume: int = 500
    preferred_delta_low: float = 0.35
    preferred_delta_high: float = 0.60
    slippage_bps: float = 5.0  # basis points on premium
    lot_size_fallback: int = 25  # only when fixture/master missing; live resolves master
    default_tick_size: float = 0.05
    min_days_to_expiry: int = 1  # default excludes 0-DTE entries


@dataclass
class Settings:
    trading_mode: str
    dhan_client_id: str = ""
    dhan_access_token: str = ""
    use_fixtures: bool = True
    use_global_context: bool = False
    event_risk: bool = False
    event_risk_note: str = ""
    n8n_pnl_webhook_url: str = ""
    sqlite_path: Path = field(default_factory=lambda: LOGS_DIR / "paper_journal.sqlite3")
    excel_path: Path = field(default_factory=lambda: LOGS_DIR / "pnl-ledger.xlsx")
    csv_path: Path = field(default_factory=lambda: LOGS_DIR / "trades.csv")
    risk: RiskDefaults = field(default_factory=RiskDefaults)
    kill_switch: bool = False
    market_timezone: str = "Asia/Kolkata"
    engine_poll_seconds: int = 30
    strategy_name: str = "regime_adaptive"
    enable_test_endpoints: bool = False
    run_engine_in_api: bool = False
    admin_api_key: str = ""  # never log/store beyond process env; compared at request time
    cors_origins: str = "http://127.0.0.1:8000,http://localhost:8000"
    backtest_data_dir: Path = field(default_factory=lambda: DATA_DIR)
    decision_log_retention: int = 2000

    @property
    def dhan_configured(self) -> bool:
        return bool(self.dhan_client_id and self.dhan_access_token)

    @property
    def paper_only(self) -> bool:
        return self.trading_mode == "paper"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _validate_risk(risk: RiskDefaults, *, engine_poll_seconds: int) -> None:
    """Validate every numeric config used at runtime. Fail closed on unsafe values."""
    if risk.starting_capital <= 0:
        raise ConfigError("STARTING_CAPITAL must be positive")
    if risk.lot_size_fallback <= 0:
        raise ConfigError("LOT_SIZE_FALLBACK must be positive")
    if engine_poll_seconds <= 0:
        raise ConfigError("ENGINE_POLL_SECONDS must be positive")
    for name, val, lo, hi in (
        ("RISK_PER_TRADE_PCT", risk.risk_per_trade_pct, 0.01, 25.0),
        ("MAX_PREMIUM_ALLOCATION_PCT", risk.max_premium_allocation_pct, 0.1, 100.0),
        ("MAX_DAILY_LOSS_PCT", risk.max_daily_loss_pct, 0.01, 50.0),
        ("STOP_LOSS_PCT", risk.stop_loss_pct, 1.0, 95.0),
        ("TARGET_PCT", risk.target_pct, 1.0, 500.0),
        ("TRAILING_STOP_PCT", risk.trailing_stop_pct, 0.5, 90.0),
        ("MAX_SPREAD_PCT", risk.max_spread_pct, 0.05, 50.0),
        ("PREFERRED_DELTA_LOW", risk.preferred_delta_low, 0.01, 0.99),
        ("PREFERRED_DELTA_HIGH", risk.preferred_delta_high, 0.01, 0.99),
        ("SLIPPAGE_BPS", risk.slippage_bps, 0.0, 500.0),
        ("DEFAULT_TICK_SIZE", risk.default_tick_size, 0.01, 10.0),
    ):
        if not (lo <= val <= hi):
            raise ConfigError(f"{name}={val} out of safe range [{lo}, {hi}]")
    if risk.preferred_delta_low > risk.preferred_delta_high:
        raise ConfigError("PREFERRED_DELTA_LOW must be <= PREFERRED_DELTA_HIGH")
    for name, val, lo, hi in (
        ("MAX_ENTRIES_PER_DAY", risk.max_entries_per_day, 1, 50),
        ("CONSECUTIVE_LOSS_COOLDOWN", risk.consecutive_loss_cooldown, 1, 20),
        ("COOLDOWN_MINUTES", risk.cooldown_minutes, 1, 24 * 60),
        ("MAX_OPEN_POSITIONS", risk.max_open_positions, 1, 5),
        ("TIME_EXIT_MINUTES_BEFORE_CLOSE", risk.time_exit_minutes_before_close, 1, 120),
        ("ENTRY_START_MINUTES_AFTER_OPEN", risk.entry_start_minutes_after_open, 0, 180),
        ("ENTRY_END_MINUTES_BEFORE_CLOSE", risk.entry_end_minutes_before_close, 0, 180),
        ("MIN_OPTION_OI", risk.min_option_oi, 0, 10_000_000),
        ("MIN_OPTION_VOLUME", risk.min_option_volume, 0, 10_000_000),
        ("MIN_DAYS_TO_EXPIRY", risk.min_days_to_expiry, 0, 30),
    ):
        if not (lo <= val <= hi):
            raise ConfigError(f"{name}={val} out of safe range [{lo}, {hi}]")


def load_settings(env_file: Path | None = None, *, override: dict | None = None) -> Settings:
    """Load settings and enforce TRADING_MODE=paper hard gate.

    Runtime sources (in order):
    1. Explicit ``env_file`` if provided (never env.example)
    2. Local ``PROJECT_ROOT/.env`` if present
    3. Process environment variables already set
    4. Safe code defaults in RiskDefaults / Settings

    ``env.example`` is a human-readable template only and is never loaded.
    """
    if env_file is not None:
        # Refuse loading the documented template as a runtime env file
        if Path(env_file).name.lower() in {"env.example", ".env.example"}:
            raise ConfigError(
                f"Refusing to load template env file {env_file!s} as runtime configuration. "
                "Copy values into a local .env or set process environment variables."
            )
        load_dotenv(env_file, override=False)
    else:
        local_env = PROJECT_ROOT / ".env"
        if local_env.exists():
            load_dotenv(local_env, override=False)
        # Also allow process-only dotenv without a file (no-op if none)
        load_dotenv(override=False)

    mode = (os.getenv("TRADING_MODE") or "paper").strip().lower()
    if override and "trading_mode" in override:
        mode = str(override["trading_mode"]).strip().lower()

    if mode != "paper":
        raise ConfigError(
            f"Unsafe TRADING_MODE={mode!r}. This system only accepts TRADING_MODE=paper. "
            "Live broker order placement is intentionally unsupported."
        )

    risk = RiskDefaults(
        starting_capital=_env_float("STARTING_CAPITAL", RiskDefaults.starting_capital),
        risk_per_trade_pct=_env_float("RISK_PER_TRADE_PCT", RiskDefaults.risk_per_trade_pct),
        max_premium_allocation_pct=_env_float(
            "MAX_PREMIUM_ALLOCATION_PCT", RiskDefaults.max_premium_allocation_pct
        ),
        max_entries_per_day=_env_int("MAX_ENTRIES_PER_DAY", RiskDefaults.max_entries_per_day),
        max_daily_loss_pct=_env_float("MAX_DAILY_LOSS_PCT", RiskDefaults.max_daily_loss_pct),
        consecutive_loss_cooldown=_env_int(
            "CONSECUTIVE_LOSS_COOLDOWN", RiskDefaults.consecutive_loss_cooldown
        ),
        cooldown_minutes=_env_int("COOLDOWN_MINUTES", RiskDefaults.cooldown_minutes),
        max_open_positions=_env_int("MAX_OPEN_POSITIONS", RiskDefaults.max_open_positions),
        stop_loss_pct=_env_float("STOP_LOSS_PCT", RiskDefaults.stop_loss_pct),
        target_pct=_env_float("TARGET_PCT", RiskDefaults.target_pct),
        trailing_stop_pct=_env_float("TRAILING_STOP_PCT", RiskDefaults.trailing_stop_pct),
        time_exit_minutes_before_close=_env_int(
            "TIME_EXIT_MINUTES_BEFORE_CLOSE", RiskDefaults.time_exit_minutes_before_close
        ),
        entry_start_minutes_after_open=_env_int(
            "ENTRY_START_MINUTES_AFTER_OPEN", RiskDefaults.entry_start_minutes_after_open
        ),
        entry_end_minutes_before_close=_env_int(
            "ENTRY_END_MINUTES_BEFORE_CLOSE", RiskDefaults.entry_end_minutes_before_close
        ),
        max_spread_pct=_env_float("MAX_SPREAD_PCT", RiskDefaults.max_spread_pct),
        min_option_oi=_env_int("MIN_OPTION_OI", RiskDefaults.min_option_oi),
        min_option_volume=_env_int("MIN_OPTION_VOLUME", RiskDefaults.min_option_volume),
        preferred_delta_low=_env_float("PREFERRED_DELTA_LOW", RiskDefaults.preferred_delta_low),
        preferred_delta_high=_env_float("PREFERRED_DELTA_HIGH", RiskDefaults.preferred_delta_high),
        slippage_bps=_env_float("SLIPPAGE_BPS", RiskDefaults.slippage_bps),
        lot_size_fallback=_env_int("LOT_SIZE_FALLBACK", RiskDefaults.lot_size_fallback),
        default_tick_size=_env_float("DEFAULT_TICK_SIZE", RiskDefaults.default_tick_size),
        min_days_to_expiry=_env_int("MIN_DAYS_TO_EXPIRY", RiskDefaults.min_days_to_expiry),
    )

    use_fixtures = _env_bool(
        "USE_FIXTURES", not bool(os.getenv("DHAN_CLIENT_ID") and os.getenv("DHAN_ACCESS_TOKEN"))
    )
    if override and "use_fixtures" in override:
        use_fixtures = bool(override["use_fixtures"])

    engine_poll = _env_int("ENGINE_POLL_SECONDS", 30)

    backtest_dir = Path(os.getenv("BACKTEST_DATA_DIR", str(DATA_DIR)))
    settings = Settings(
        trading_mode=mode,
        dhan_client_id=os.getenv("DHAN_CLIENT_ID", "").strip(),
        dhan_access_token=os.getenv("DHAN_ACCESS_TOKEN", "").strip(),
        use_fixtures=use_fixtures,
        use_global_context=_env_bool("USE_GLOBAL_CONTEXT", False),
        event_risk=_env_bool("EVENT_RISK", False),
        event_risk_note=(os.getenv("EVENT_RISK_NOTE") or "").strip(),
        n8n_pnl_webhook_url=os.getenv("N8N_PNL_WEBHOOK_URL", "").strip(),
        sqlite_path=Path(os.getenv("SQLITE_PATH", str(LOGS_DIR / "paper_journal.sqlite3"))),
        excel_path=Path(os.getenv("EXCEL_PATH", str(LOGS_DIR / "pnl-ledger.xlsx"))),
        csv_path=Path(os.getenv("CSV_PATH", str(LOGS_DIR / "trades.csv"))),
        risk=risk,
        kill_switch=_env_bool("KILL_SWITCH", False),
        engine_poll_seconds=engine_poll,
        strategy_name=os.getenv("STRATEGY_NAME", "regime_adaptive").strip() or "regime_adaptive",
        enable_test_endpoints=_env_bool("ENABLE_TEST_ENDPOINTS", False),
        run_engine_in_api=_env_bool("RUN_ENGINE_IN_API", False),
        admin_api_key=(os.getenv("ADMIN_API_KEY") or "").strip(),
        cors_origins=(
            os.getenv("CORS_ORIGINS") or "http://127.0.0.1:8000,http://localhost:8000"
        ).strip(),
        backtest_data_dir=backtest_dir,
        decision_log_retention=_env_int("DECISION_LOG_RETENTION", 2000),
    )

    if override:
        for key, value in override.items():
            if key in {"trading_mode"}:
                # already applied above; re-check after loop
                settings.trading_mode = str(value).strip().lower()
                continue
            if key == "risk" and isinstance(value, RiskDefaults):
                settings.risk = value
                continue
            if key == "engine_poll_seconds":
                settings.engine_poll_seconds = int(value)
                continue
            if hasattr(settings, key):
                setattr(settings, key, value)

    # Fail closed after all programmatic overrides are applied
    if settings.trading_mode != "paper":
        raise ConfigError(
            f"Unsafe TRADING_MODE={settings.trading_mode!r}. This system only accepts TRADING_MODE=paper. "
            "Live broker order placement is intentionally unsupported."
        )
    _validate_risk(settings.risk, engine_poll_seconds=settings.engine_poll_seconds)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURE_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    BACKTESTS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return settings


def fixture_isolated_settings(base: Settings | None = None) -> Settings:
    """Return settings that write only under output/logs/fixture/ — never live journal."""
    s = base or load_settings(override={"use_fixtures": True})
    s.use_fixtures = True
    FIXTURE_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    s.sqlite_path = FIXTURE_LOGS_DIR / "fixture_journal.sqlite3"
    s.excel_path = FIXTURE_LOGS_DIR / "fixture-pnl-ledger.xlsx"
    s.csv_path = FIXTURE_LOGS_DIR / "fixture-trades.csv"
    return s

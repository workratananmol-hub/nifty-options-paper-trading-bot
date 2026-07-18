"""CLI entry points for paper research system."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.config import ConfigError, load_settings
from src.data.fixtures import ensure_fixture_files
from src.data.market_context import build_market_context
from src.data.dhan_adapter import create_market_data_source
from src.engine.paper_engine import PaperEngine
from src.backtest.engine import evaluate_strategies, load_ohlcv_csv


def cmd_fixture_demo(args: argparse.Namespace) -> int:
    from src.config import fixture_isolated_settings

    # Always isolate fixture demo from live paper journal unless --sqlite override
    settings = fixture_isolated_settings(load_settings(override={"use_fixtures": True}))
    if args.sqlite:
        settings.sqlite_path = Path(args.sqlite)
    ensure_fixture_files()
    engine = PaperEngine(settings=settings)
    result = engine.run_fixture_demo()
    print(json.dumps({
        "ok": True,
        "mode": "PAPER ONLY",
        "closed_trades": result.get("status", {}).get("closed_trades"),
        "ledgers": result.get("ledgers"),
        "actions": result.get("actions"),
        "fixture_pnl_is_not_evidence": True,
        "note": "Fixture demo storage is isolated from live paper journal.",
    }, indent=2, default=str))
    return 0


def cmd_analyze_once(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.fixtures:
        settings.use_fixtures = True
    engine = PaperEngine(settings=settings)
    out = engine.run_once(force=args.force)
    print(json.dumps(out, indent=2, default=str))
    return 0


def cmd_run_engine(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.fixtures:
        settings.use_fixtures = True
    engine = PaperEngine(settings=settings)
    if args.once:
        print(json.dumps(engine.run_once(force=True), indent=2, default=str))
        return 0
    engine.run_forever()
    return 0


def cmd_export_ledger(args: argparse.Namespace) -> int:
    settings = load_settings()
    engine = PaperEngine(settings=settings)
    paths = engine.export_ledgers()
    print(json.dumps(paths, indent=2))
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    from src.backtest.engine import BACKTEST_SCHEMA_HELP, BacktestDataError

    try:
        df = load_ohlcv_csv(args.csv)
    except BacktestDataError as exc:
        print(f"BACKTEST DATA ERROR: {exc}", file=sys.stderr)
        print(BACKTEST_SCHEMA_HELP, file=sys.stderr)
        return 2
    result = evaluate_strategies(
        df,
        starting_capital=args.capital,
        data_label="research",
    )
    print(json.dumps(result, indent=2, default=str))
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.fixtures:
        settings.use_fixtures = True
    src = create_market_data_source(settings)
    ctx = build_market_context(src, use_global=args.global_ctx)
    print(json.dumps(ctx.to_dict(), indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m src.cli", description="NIFTY paper options research CLI")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("fixture-demo", help="Offline deterministic paper trade demo")
    d.add_argument("--sqlite", default=None)
    d.set_defaults(func=cmd_fixture_demo)

    a = sub.add_parser("analyze-once", help="One analysis/execution cycle")
    a.add_argument("--fixtures", action="store_true")
    a.add_argument("--force", action="store_true", help="Ignore session window (still paper-only)")
    a.set_defaults(func=cmd_analyze_once)

    e = sub.add_parser("run-engine", help="Continuous paper engine")
    e.add_argument("--fixtures", action="store_true")
    e.add_argument("--once", action="store_true")
    e.set_defaults(func=cmd_run_engine)

    x = sub.add_parser("export-ledger", help="Export Excel/CSV ledgers from SQLite journal")
    x.set_defaults(func=cmd_export_ledger)

    b = sub.add_parser(
        "backtest",
        help=(
            "Evidence-safe options backtest from CSV. Required columns: "
            "timestamp, open, high, low, close, volume, ce_bid, ce_ask, pe_bid, pe_ask, "
            "quantity|lot_size. Never substitutes spot for premium. Synthetic API smoke "
            "never declares a winner; research winner needs OOS+holdout evidence."
        ),
    )
    b.add_argument(
        "--csv",
        required=True,
        help="Path to CSV with full options quote schema (see help text)",
    )
    b.add_argument("--capital", type=float, default=100_000.0)
    b.set_defaults(func=cmd_backtest)

    c = sub.add_parser("context", help="Print current market context snapshot")
    c.add_argument("--fixtures", action="store_true")
    c.add_argument("--global-ctx", action="store_true")
    c.set_defaults(func=cmd_context)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

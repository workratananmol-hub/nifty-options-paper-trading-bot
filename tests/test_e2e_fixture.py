from pathlib import Path

from openpyxl import load_workbook

from src.data.fixtures import ensure_fixture_files
from src.engine.paper_engine import PaperEngine


def test_fixture_demo_closes_trade_and_writes_ledger(paper_settings, tmp_paths):
    ensure_fixture_files()
    paper_settings.strategy_name = "regime_adaptive"
    engine = PaperEngine(settings=paper_settings)
    result = engine.run_fixture_demo()
    trades = engine.journal.list_trades()
    assert len(trades) >= 1
    # Genuine regime_adaptive path — no forced/fabricated round trip
    assert result.get("forced_round_trip") is False
    last = trades[-1]
    assert last.strategy == "regime_adaptive"
    assert tmp_paths["excel"].exists()
    assert tmp_paths["csv"].exists()
    assert tmp_paths["sqlite"].exists()
    wb = load_workbook(tmp_paths["excel"])
    assert "Trades" in wb.sheetnames
    assert "Daily PnL" in wb.sheetnames
    assert "Summary" in wb.sheetnames
    # at least one data row beyond header
    assert wb["Trades"].max_row >= 2
    assert result["status"]["mode"] == "PAPER ONLY"
    # Ensure strategy field on status is regime_adaptive
    assert result["status"]["strategy"] == "regime_adaptive"


def test_fixture_demo_no_force_marker_in_actions(paper_settings, tmp_paths):
    ensure_fixture_files()
    engine = PaperEngine(settings=paper_settings)
    result = engine.run_fixture_demo()
    for action in result.get("actions") or []:
        assert not action.get("fixture_forced")
        assert "fixture_forced" not in action

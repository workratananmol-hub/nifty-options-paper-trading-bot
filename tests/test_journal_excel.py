from datetime import datetime
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from src.engine.excel_export import export_ledgers
from src.engine.journal import PaperJournal
from src.models.types import PaperTrade

IST = ZoneInfo("Asia/Kolkata")


def test_journal_and_excel_sheets(tmp_paths):
    j = PaperJournal(tmp_paths["sqlite"])
    t = PaperTrade(
        trade_id="P-test1",
        security_id="FCE22400",
        symbol="NIFTYCE",
        option_type="CE",
        strike=22400,
        expiry="2026-03-12",
        direction="LONG_CE",
        lots=1,
        quantity=65,
        entry_price=100,
        exit_price=120,
        entry_fees=25,
        exit_fees=30,
        slippage_cost=2,
        pnl=1000,
        pnl_pct=10,
        entry_time=datetime(2026, 3, 10, 10, 0, tzinfo=IST),
        exit_time=datetime(2026, 3, 10, 11, 0, tzinfo=IST),
        exit_reason="TARGET",
        strategy="test",
        lot_size=65,
    )
    j.save_trade(t)
    trades = j.list_trades()
    assert len(trades) == 1
    paths = export_ledgers(
        trades,
        excel_path=tmp_paths["excel"],
        csv_path=tmp_paths["csv"],
        starting_capital=200_000,
    )
    assert tmp_paths["csv"].exists()
    wb = load_workbook(tmp_paths["excel"])
    assert set(wb.sheetnames) >= {"Trades", "Daily PnL", "Summary"}
    assert wb["Summary"]["A2"].value == "mode"
    assert "PAPER" in str(wb["Summary"]["B2"].value)

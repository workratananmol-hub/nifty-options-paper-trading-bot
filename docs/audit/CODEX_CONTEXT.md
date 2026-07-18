# Trading Bot Codex Context

Last updated: 2026-07-18

## Project

Paper-only **NIFTY 50 options** research and simulated-execution system.

- Live broker orders: **unsupported and blocked**
- Default mode: fixtures offline; optional Dhan **market data** when credentials set
- Stack: Python 3.14, FastAPI, pandas, openpyxl, optional dhanhq + yfinance

## Paths

- Root: `D:/workspace/projects/trading-bot/`
- Source: `src/`
- Tests: `tests/`
- Docs: `docs/`
- Automation: `automation/pnl-to-google-sheets-webhook.json`
- Output: `output/logs/`, `output/cache/`, `output/backtests/`

## Safety rules

- `TRADING_MODE` must be `paper`
- Never commit secrets; never print access tokens
- No place/modify/cancel order integration
- Prefer fixtures in tests

## Commands

```text
python -m pytest -q
python -m src.cli fixture-demo
python -m uvicorn src.api:app --port 8000
```

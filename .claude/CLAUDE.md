# AI Trading Bot — NIFTY Paper Options

Read and follow the repository-root [`AGENTS.md`](../AGENTS.md) before changing this project. Repository instructions are self-contained; do not depend on machine-local files.

## What This Is
Paper-only NIFTY 50 options research + simulated execution. Never places real broker orders.

## Stack / Tools
Python 3.14, FastAPI, pandas, openpyxl, optional dhanhq (market data only), optional yfinance

## Key Folders
- src/strategies/  → strategy lab + contract selector
- src/data/        → Dhan RO adapter, fixtures, context
- src/engine/      → paper engine, journal, Excel
- src/backtest/    → walk-forward evaluator
- docs/            → setup, research, risk, strategy
- automation/      → inactive n8n Google Sheets webhook
- output/          → logs, cache, backtests

## Project-Specific Rules
- TRADING_MODE=paper only (hard gate)
- NEVER hardcode API keys — use .env files only
- NEVER call Dhan place/modify/cancel order APIs
- All backtest results → output/backtests/
- All trade logs → output/logs/
- Defined-risk long options only; no overnight holds

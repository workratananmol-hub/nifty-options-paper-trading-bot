# Contributing

Thanks for your interest in improving this **paper-only** NIFTY options research project.

## Non-negotiable rules

1. **No live trading.** Do not add broker order placement, modify, cancel, or any execution path.
2. **No secrets in git.** Never commit `.env`, tokens, client secrets, private keys, or real account identifiers. Use `.env.example` placeholders only.
3. **Paper mode stays hard-gated.** `TRADING_MODE` must remain `paper` only in `src/config.py`.
4. **Dhan stays read-only.** Extend market-data methods only; never expose order APIs on `DhanReadOnlyAdapter`.
5. **No profitability claims.** Research metrics and paper P&L are not live results and do not imply edge.
6. **Defined-risk long options only.** No naked short options, martingale, or overnight holds by design.

If a change needs live execution, it belongs in a **different repository**, not this one.

## Development setup

### Windows (PowerShell)

```powershell
git clone https://github.com/workratananmol-hub/nifty-options-paper-trading-bot.git
cd nifty-options-paper-trading-bot
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env locally — never commit it
python -m pytest -q
```

### Unix / macOS

```bash
git clone https://github.com/workratananmol-hub/nifty-options-paper-trading-bot.git
cd nifty-options-paper-trading-bot
python -m pip install -r requirements.txt
cp .env.example .env
python -m pytest -q
```

Optional live **market data** (still paper fills only) requires Dhan credentials **and** a Data API entitlement. Leave credentials empty to run offline fixtures.

## What to work on

Good contributions:

- Bug fixes that preserve paper-only behavior
- Clearer docs, tests, risk gates, or auditability
- Fixture/backtest data validation improvements
- CI, safety scanners, and documentation polish

Out of scope:

- Live order routers, broker SDKs for execution, auto-login to trading terminals
- Guaranteed-profit strategies or “AI certainty” marketing
- Committing personal journals under `output/`

## Pull request checklist

- [ ] `python -m pytest -q` passes
- [ ] `python scripts/check_public_release_safety.py` passes
- [ ] No new secrets, tokens, or real account IDs
- [ ] No order-placement surface in `src/` or `automation/`
- [ ] Docs updated if behavior or commands changed
- [ ] Paper-only / research-only language preserved

## Code style

- Prefer existing patterns in `src/`
- Fail closed on missing quotes, OI, depth, or unsafe config
- Keep fixture demo storage isolated under `output/logs/fixture/`
- Avoid new runtime dependencies unless clearly necessary

## Safety tests

Primary guards:

- `tests/test_safety_no_live_orders.py` — scans for order surfaces
- `tests/test_config_gate.py` — paper mode hard gate
- `scripts/check_public_release_safety.py` — release hygiene (secrets patterns + order denylist)

## Communication

- Use GitHub issues for bugs and research-scope features
- Security-sensitive reports: see [SECURITY.md](SECURITY.md)
- Be kind; see [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

## License

By contributing, you agree that your contributions are licensed under the MIT License in [LICENSE](LICENSE).

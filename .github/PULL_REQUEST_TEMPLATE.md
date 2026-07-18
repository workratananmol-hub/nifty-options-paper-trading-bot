## Summary

<!-- What changed and why -->

## Type of change

- [ ] Bug fix (paper-only behavior preserved)
- [ ] Docs / community / CI
- [ ] Research feature (still paper-only)
- [ ] Tests / safety gates

## Safety checklist (required)

- [ ] No live broker order placement, modify, or cancel paths added
- [ ] No secrets, tokens, real account IDs, or private keys committed
- [ ] `TRADING_MODE=paper` hard gate still enforced
- [ ] `DhanReadOnlyAdapter` remains market-data only (if touched)
- [ ] No profitability or AI-certainty claims introduced
- [ ] `python -m pytest -q` passes
- [ ] `python scripts/check_public_release_safety.py` passes

## Test plan

<!-- Commands you ran -->

```text
python -m pytest -q
python scripts/check_public_release_safety.py
```

## Notes for reviewers

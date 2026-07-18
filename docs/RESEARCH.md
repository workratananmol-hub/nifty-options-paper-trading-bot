# Research notes — NIFTY options strategy families & implementation choice

## Why there is no universal “best” NIFTY options strategy

Markets rotate through trend, mean-reversion, high-IV crush, event jumps, and liquidity droughts. A strategy that harvests theta in calm regimes can blow up on event days; breakout long premium can bleed in chop. Edge, if any, is **conditional** on regime, costs, and execution quality — not a single GitHub README recipe.

**“Best” is never declared** in this system until real Dhan historical walk-forward OOS evidence meets sample-size and quality thresholds. Synthetic smoke runs return all candidates with `winner: null`. Nothing here implies profitability.

## Major strategy families (comparison)

| Family | Edge hypothesis | Failure mode | Paper system stance |
| --- | --- | --- | --- |
| Directional long premium (CE/PE) | Capture sharp index moves | Theta + IV crush | **Implemented (only style allowed)** |
| Short straddle/strangle | Theta harvest | Gap / IV expansion | **Rejected** (undefined risk) |
| Credit spreads | Defined-risk short vol | Wrong-way trend | Not implemented (still short-vol bias) |
| Debit spreads | Cheaper directional | Liquidity both legs | Future research; complexity |
| Iron condor / butterfly | Range + theta | Expansion days | Rejected for auto paper v1 |
| ORB / VWAP day-trade | Intraday structure | Fake breaks | Candidates + regime adaptive |
| OI/PCR overlays | Positioning confirmation | Lagging OI | Soft confirm; missing OI fail-closed |
| ML black boxes | Pattern discovery | Overfit / leak | Out of scope for v1 |

## GitHub / open-source review (why custom safe build)

Reviewed conceptually for fit (not vendored):

| Project | What it is | Why not adopt as-is |
| --- | --- | --- |
| **DhanHQ-py** (official) | Broker SDK: market + **orders** | We use market-data patterns only; order APIs intentionally unused and **absent** from adapter surface |
| **RakshaQuant** | Quant/trading research tooling | Broader scope; not a paper-only NIFTY options desk with our risk gates |
| **dhan-trader-bot** | Bot patterns around Dhan | Typically assumes live execution path — unsafe default for this project |
| **SpreadGuard** | Spread/risk oriented ideas | Useful risk inspiration; not a full read-only research + paper journal stack |

**Justification for custom implementation:** hard paper-mode gate, explicit no-order surface, fixture/replay offline path, SQLite+Excel audit trail, contract liquidity fail-closed selection, walk-forward refusal to crown winners, and n8n sheet logging without broker nodes.

## Practical observable data universe

Observable / partially observable in this system:

- NIFTY / BankNifty spot (Dhan or fixtures)
- Option chain (official v2 `data.oc[strike].ce/pe`): LTP, bid/ask (`top_bid_price`/`top_ask_price`), quantities, OI, volume, IV, nested greeks, security_id when vendor supplies them
- Historical candles; expired options **if** SDK/account exposes them (columnar `data.ce`/`data.pe` normalized to timestamped rows)
- NIFTY 50 constituents list (NSE CSV + cache + bundled fallback); live advance breadth when equity IDs resolve and batch quotes succeed
- Nearest NIFTY FUTIDX from security master + futures basis vs spot when quote succeeds
- Global proxies via yfinance **only when** `USE_GLOBAL_CONTEXT=true` (USDINR, crude, gold, US indices, Nikkei, Hang Seng, US VIX, NIFTY/BN proxies)
- Event-risk as an **input flag** (`EVENT_RISK` / fixture field), not an automatic economic calendar

## Unobservable / causal limits (honest)

Not claimed and never fabricated:

- Complete causal state of the market
- Perfect India VIX always
- Full depth ladder beyond top of book
- Guaranteed lot-size without master file
- Constituent breadth when master/quotes fail → `None`
- Futures basis when FUTIDX unresolved → `None`
- Profitability, edge, or “best strategy” without adequate OOS evidence

## Read-only Dhan integration

Official option-chain flow:

1. `expiry_list(under_security_id, 'IDX_I')`
2. Choose nearest **non-expired** expiry
3. `option_chain(under_security_id, 'IDX_I', expiry_iso)`
4. Parse `response['data']['oc'][strike]['ce'|'pe']`

`DhanReadOnlyAdapter` has **no** `place_order` / `modify_order` / `cancel_order` (or related) methods.

## Safety architecture

- `TRADING_MODE=paper` hard gate in `src/config.py`
- Config loads process env + local `.env` only — **never** `.env.example`
- `DhanReadOnlyAdapter` has zero execution attributes
- Safety tests scan `src/` and `automation/` for order surfaces and assert attributes absent
- Paper engine only writes local journal/ledger and optional webhook

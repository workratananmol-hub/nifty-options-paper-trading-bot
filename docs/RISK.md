# Risk defaults (paper research)

All trading is **defined-risk long options only** (buy CE/PE).
Forbidden by design: naked option selling, martingale, averaging down, overnight holds, live broker orders.

## Defaults

| Control | Default | Env var |
| --- | --- | --- |
| Starting paper capital | **₹1,00,000** | `STARTING_CAPITAL` |
| Risk per trade (stop sizing) | **1.0%** of **current equity** | `RISK_PER_TRADE_PCT` |
| Max premium allocation | **8%** of **current equity** | `MAX_PREMIUM_ALLOCATION_PCT` |
| Max entries / day | 2 | `MAX_ENTRIES_PER_DAY` |
| Max daily loss | **1.5%** of **starting capital** (day-loss baseline) | `MAX_DAILY_LOSS_PCT` |
| Consecutive loss cooldown | 2 losses → 60 min | `CONSECUTIVE_LOSS_COOLDOWN`, `COOLDOWN_MINUTES` |
| Max open positions | **1** | `MAX_OPEN_POSITIONS` |
| Stop loss | **25%** of premium | `STOP_LOSS_PCT` |
| Target | **35%** of premium | `TARGET_PCT` |
| Trailing stop | 20% off peak after half-target | `TRAILING_STOP_PCT` |
| Time exit | 20 min before close | `TIME_EXIT_MINUTES_BEFORE_CLOSE` |
| Entry window | 20 min after open → 60 min before close | `ENTRY_START_*`, `ENTRY_END_*` |
| Max bid/ask spread | **2%** | `MAX_SPREAD_PCT` |
| Min OI / volume | **5000 / 500** | `MIN_OPTION_OI`, `MIN_OPTION_VOLUME` |
| Top-of-book | ≥ **total selected quantity** at fill; ≥ one lot at select | (selector + fills) |
| Delta preference | 0.35–0.60 | `PREFERRED_DELTA_*` |
| Slippage | 5 bps | `SLIPPAGE_BPS` |
| Tick size | 0.05 default | `DEFAULT_TICK_SIZE` |
| Kill switch | off | `KILL_SWITCH` / API |

All values remain configurable via env / `RiskDefaults` and are fixture-compatible.
**Zero trades is acceptable** when cash/fees/depth disallow size. The engine never forces one lot.

### Cash vs day-loss baseline

- **Sizing & premium caps** use **current liquid cash/equity**.
- **Daily loss limit** uses **starting capital** as the explicit baseline (not ratcheting equity).
- Entry requires cash ≥ **premium + estimated entry fees**.
- Open MTM for day-loss exit includes **estimated exit fees/slippage**.

## Paper fills & costs (approx. July 2026)

- Buy at **ask**, sell at **bid**, plus slippage model; prices/stops/targets rounded to tick.
- Stale/missing quotes or missing quote timestamp → fill rejected.
- Total selected quantity must be covered by top-of-book depth.
- Entry and exit slippage both recorded.
- Approximate Indian option fees in `src/costs.py` (**label: APPROXIMATE**):
  - Option **sale STT ~0.15%** of premium
  - **GST 18%** on brokerage + exchange transaction + SEBI + **IPFT**/taxable charges
  - Stamp duty on buy; flat brokerage default ₹20/side
  - Rates configurable; not a brokerage contract note

## Session

- Timezone: `Asia/Kolkata`
- Regular session approx 09:15–15:30
- Candles sessionized to current IST day for OR/VWAP; duplicate/out-of-order raw minutes fail closed
- Forced flatten near close; no overnight inventory
- After hours: no full context fetch when flat; mark-only when open
- NSE F&O holiday calendar maintained for **2025** and **2026** (includes special **15-Jan-2026** closure). Sources: NSE exchange holiday circulars (`nseindia.com` holidays / exchange communication). Years without a maintained calendar → `calendar_unknown` and unattended entry fails closed.

## Kill switch & risk exit

When kill switch active: no new entries; open paper position is closed on next cycle if quotes available.
When marked day loss (realized + open net MTM) breaches the configured daily limit: risk exit.

## Persistence

- Risk state restores **cash=0 exactly**, `cooldown_until`, and notes.
- **Entry** open-position + risk state + entry event is **one SQLite transaction**.
- **Close** trade + clear position + risk state is **one SQLite transaction**.
- Trades ordered chronologically by `exit_time`.
- Fixture/demo storage is fully isolated under `output/logs/fixture/`.

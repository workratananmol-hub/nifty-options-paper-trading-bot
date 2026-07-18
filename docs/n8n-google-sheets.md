# n8n Google Sheets webhook (paper PnL)

Optional, **inactive** automation template. Logs **closed paper trades** only. No broker nodes.

## Template file

[`automation/pnl-to-google-sheets-webhook.json`](../automation/pnl-to-google-sheets-webhook.json)

| Property | Value |
| --- | --- |
| Name | Paper PnL to Google Sheets (INACTIVE TEMPLATE) |
| `active` | `false` (default) |
| Nodes | Webhook → Code (normalize) → Google Sheets append → Respond |

Placeholders you must replace locally (never commit real values):

- `REPLACE_WITH_WEBHOOK_ID`
- `REPLACE_WITH_GOOGLE_SHEET_ID`
- Google Sheets OAuth credential id/name inside n8n

## Expected payload

The paper engine / webhook client posts JSON shaped like:

```json
{
  "event": "paper_trade_closed",
  "mode": "paper",
  "trade": {
    "trade_id": "...",
    "symbol": "NIFTY",
    "direction": "long",
    "option_type": "CE",
    "strike": 0,
    "expiry": "YYYY-MM-DD",
    "lots": 1,
    "entry_price": 0,
    "exit_price": 0,
    "pnl": 0,
    "exit_reason": "...",
    "strategy": "regime_adaptive",
    "entry_time": "...",
    "exit_time": "..."
  }
}
```

The Code node flattens `trade` fields for a sheet row. Mode defaults to `paper`.

## Setup steps

1. Import the JSON into your n8n instance.
2. Create a Google Sheet with a tab named `PaperTrades` (or change the node).
3. Connect Google Sheets OAuth in n8n (credential stays in n8n, not in git).
4. Set the spreadsheet document id on the Sheets node.
5. Activate the workflow only after placeholders are replaced.
6. Copy the production webhook URL into local `.env`:

   ```env
   N8N_PNL_WEBHOOK_URL=https://your-n8n.example/webhook/paper-pnl
   ```

7. Restart the paper engine/API so it can POST closed trades.

## Safety

- Workflow must remain free of Dhan/Zerodha/Kite/order nodes (enforced by tests).
- Do not store access tokens in the repo JSON.
- Disable the workflow when not needed.
- Sheet contents are **paper research logs**, not brokerage contract notes.

## Related code

- `src/engine/webhook.py` — outbound paper event POST
- `tests/test_safety_no_live_orders.py` — asserts no broker nodes in the template

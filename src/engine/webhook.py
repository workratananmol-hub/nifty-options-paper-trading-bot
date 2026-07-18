"""Optional n8n webhook callback on closed paper trades (no broker actions)."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

from src.models.types import PaperTrade

logger = logging.getLogger(__name__)


def trade_webhook_payload(trade: PaperTrade) -> dict[str, Any]:
    return {
        "event": "paper_trade_closed",
        "mode": "paper",
        "trade": trade.to_dict(),
    }


def post_pnl_webhook(url: str, trade: PaperTrade, *, timeout: float = 8.0) -> bool:
    if not url:
        return False
    data = json.dumps(trade_webhook_payload(trade)).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "trading-bot-paper/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.info("n8n webhook failed (ignored): %s", exc)
        return False

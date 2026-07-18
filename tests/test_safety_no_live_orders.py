"""Scan source and automation for live order capability."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
AUTO = ROOT / "automation"

# Patterns that indicate real broker order capability (calls / endpoints)
FORBIDDEN_PATTERNS = [
    r"place_order\s*\(",
    r"modify_order\s*\(",
    r"cancel_order\s*\(",
    r"place_slice_order\s*\(",
    r"/orders\b",
    r"LiveExecutor",
    r"live_executor",
    r"BrokerExecutionAdapter",
    r"create_order\s*\(",
]

EXECUTION_ATTRS = (
    "place_order",
    "modify_order",
    "cancel_order",
    "place_slice_order",
    "cancel_all",
    "super_order",
    "forever_order",
    "convert_position",
)


def _iter_text_files():
    for base in (SRC, AUTO):
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix.lower() in {".py", ".json", ".md", ".txt", ".yml", ".yaml"}:
                if "__pycache__" in p.parts:
                    continue
                yield p


def test_no_forbidden_order_calls_in_source():
    offenders: list[str] = []
    for path in _iter_text_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.name == "test_safety_no_live_orders.py":
            continue
        # Denylist string constants are allowed; callable invocations are not
        for pat in FORBIDDEN_PATTERNS:
            if re.search(pat, text):
                # Allow mentions inside FORBIDDEN_DHAN_METHODS frozenset and comments
                if path.name == "dhan_adapter.py" and "FORBIDDEN_DHAN_METHODS" in text:
                    # ensure no actual method definitions or client calls
                    if re.search(r"def\s+" + pat.replace(r"\s*\(", r"\s*\("), text):
                        offenders.append(f"{path.relative_to(ROOT)}: defined {pat}")
                    if "self._client.place_order" in text or "self._client.modify_order" in text:
                        offenders.append(f"{path.relative_to(ROOT)}: client order call")
                    # place_order( as a call pattern should not appear outside denylist strings
                    # The pattern place_order\s*\( matches denylist? No — denylist uses "place_order" without (
                    continue
                offenders.append(f"{path.relative_to(ROOT)}: pattern {pat}")
    assert not offenders, "Forbidden live-order surface found:\n" + "\n".join(offenders)


def test_dhan_adapter_has_no_execution_attributes():
    from src.data import dhan_adapter as mod
    from src.data.dhan_adapter import DhanReadOnlyAdapter, FORBIDDEN_DHAN_METHODS

    for name in EXECUTION_ATTRS:
        assert name in FORBIDDEN_DHAN_METHODS
        assert not hasattr(DhanReadOnlyAdapter, name), f"execution attribute present: {name}"
        assert name not in DhanReadOnlyAdapter.__dict__, f"execution method defined: {name}"

    # Source must not define execution methods on the adapter class
    src = Path(mod.__file__).read_text(encoding="utf-8")
    for name in ("place_order", "modify_order", "cancel_order"):
        assert f"def {name}" not in src
        assert f"self._client.{name}" not in src


def test_n8n_workflow_has_no_broker_nodes():
    path = AUTO / "pnl-to-google-sheets-webhook.json"
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    lower = text.lower()
    for bad in ("dhan", "place_order", "broker", "zerodha", "kite", "order_placement"):
        assert bad not in lower
    assert "n8n-nodes-base.webhook" in text or "Webhook" in text
    assert "googleSheets" in text or "Google Sheets" in text

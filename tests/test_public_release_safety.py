"""Thin test wrapper around the public-release safety script."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_public_release_safety.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_public_release_safety", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_public_release_safety_script_passes():
    mod = _load_module()
    assert mod.main() == 0


def test_public_release_safety_script_exists():
    assert SCRIPT.is_file()

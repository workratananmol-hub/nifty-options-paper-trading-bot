#!/usr/bin/env python3
"""Public-release safety gate (no network, no credentials).

Fails closed when the tree looks unsafe to publish:
- Broker order-placement call surfaces under src/ or automation/
- Dhan adapter defines execution methods
- Tracked-looking secret file basenames under the repo (excluding examples)
- TRADING_MODE paper hard gate missing from config

Exit 0 = OK, 1 = violations found.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
AUTO = ROOT / "automation"
CONFIG = SRC / "config.py"
ADAPTER = SRC / "data" / "dhan_adapter.py"

FORBIDDEN_CALL_PATTERNS = [
    r"place_order\s*\(",
    r"modify_order\s*\(",
    r"cancel_order\s*\(",
    r"place_slice_order\s*\(",
    r"BrokerExecutionAdapter",
    r"LiveExecutor",
    r"live_executor",
    r"create_order\s*\(",
]

EXECUTION_METHOD_DEFS = (
    "def place_order",
    "def modify_order",
    "def cancel_order",
    "def place_slice_order",
    "def cancel_all",
    "def super_order",
    "def forever_order",
    "def convert_position",
)

SECRET_BASENAMES = {
    ".env",
    "credentials.json",
    "service-account.json",
    "id_rsa",
    "id_ed25519",
}

# Paths we never treat as publishable runtime dumps if present at repo root scan
RUNTIME_GLOBS = (
    "output/**/*.sqlite3",
    "output/**/*.xlsx",
    "output/**/*.csv",
)

SKIP_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".antigravity",
    "output",
}

TEXT_SUFFIXES = {
    ".py",
    ".json",
    ".md",
    ".txt",
    ".yml",
    ".yaml",
    ".html",
    ".toml",
    ".ini",
    ".example",
}

HIGH_CONFIDENCE_SECRET_PATTERNS = (
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{12,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{16,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)

SECRET_ASSIGNMENT = re.compile(
    r"(?m)^[ \t]*(DHAN_ACCESS_TOKEN|DHAN_API_SECRET|API_SECRET|CLIENT_SECRET|"
    r"ADMIN_API_KEY|OPENAI_API_KEY|PASSWORD)[ \t]*=[ \t]*([^#\r\n]*)"
)
CLIENT_ID_ASSIGNMENT = re.compile(r"(?m)^[ \t]*DHAN_CLIENT_ID[ \t]*=[ \t]*(\d{6,})[ \t]*$")
PLACEHOLDER_FRAGMENTS = ("your_", "replace_", "example", "placeholder", "<", "{")


def _iter_scan_files() -> list[Path]:
    files: list[Path] = []
    for base in (SRC, AUTO):
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            if any(part in SKIP_DIR_NAMES for part in p.parts):
                continue
            if p.suffix.lower() in {".py", ".json", ".md", ".txt", ".yml", ".yaml"}:
                files.append(p)
    return files


def _iter_publishable_text_files() -> list[Path]:
    files: list[Path] = []
    for p in ROOT.rglob("*"):
        if not p.is_file() or any(part in SKIP_DIR_NAMES for part in p.parts):
            continue
        if p.name == ".env.example" or p.suffix.lower() in TEXT_SUFFIXES:
            files.append(p)
    return files


def check_order_surfaces() -> list[str]:
    offenders: list[str] = []
    for path in _iter_scan_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT).as_posix()
        # Adapter denylist constants may mention method names without calls
        for pat in FORBIDDEN_CALL_PATTERNS:
            if not re.search(pat, text):
                continue
            if path.name == "dhan_adapter.py" and "FORBIDDEN_DHAN_METHODS" in text:
                if re.search(r"self\._client\.(place_order|modify_order|cancel_order)", text):
                    offenders.append(f"{rel}: client order call")
                if re.search(r"def\s+(place_order|modify_order|cancel_order)\b", text):
                    offenders.append(f"{rel}: execution method defined")
                continue
            offenders.append(f"{rel}: forbidden pattern /{pat}/")
    return offenders


def check_adapter_surface() -> list[str]:
    offenders: list[str] = []
    if not ADAPTER.exists():
        return [f"missing {ADAPTER.relative_to(ROOT).as_posix()}"]
    text = ADAPTER.read_text(encoding="utf-8", errors="replace")
    for needle in EXECUTION_METHOD_DEFS:
        if needle in text:
            offenders.append(f"dhan_adapter.py: contains {needle!r}")
    if "FORBIDDEN_DHAN_METHODS" not in text:
        offenders.append("dhan_adapter.py: FORBIDDEN_DHAN_METHODS missing")
    if "class DhanReadOnlyAdapter" not in text:
        offenders.append("dhan_adapter.py: DhanReadOnlyAdapter missing")
    return offenders


def check_paper_gate() -> list[str]:
    offenders: list[str] = []
    if not CONFIG.exists():
        return ["src/config.py missing"]
    text = CONFIG.read_text(encoding="utf-8", errors="replace")
    if "TRADING_MODE" not in text:
        offenders.append("config.py: TRADING_MODE not referenced")
    if 'mode != "paper"' not in text and "!= \"paper\"" not in text:
        # also accept single-quoted form already covered; check phrase
        if '!= "paper"' not in text and "!= 'paper'" not in text:
            offenders.append("config.py: paper hard-gate comparison not found")
    if "Live broker order placement is intentionally unsupported" not in text:
        offenders.append("config.py: paper-only error messaging missing")
    return offenders


def check_secret_basenames() -> list[str]:
    """Flag secret-like basenames present in the working tree (not under skipped dirs)."""
    offenders: list[str] = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in p.parts):
            continue
        # .env.example is the public template
        if p.name == ".env.example":
            continue
        if p.name in SECRET_BASENAMES or (
            p.name.startswith(".env.") and p.name != ".env.example"
        ):
            # Local .env is expected for developers; warn only if inside publishable trees
            rel = p.relative_to(ROOT).as_posix()
            if p.name == ".env" and p.parent == ROOT:
                # OK locally; must stay gitignored — do not fail tree scan for local dev
                continue
            if rel.startswith("docs/") or rel.startswith("src/") or rel.startswith("automation/"):
                offenders.append(f"secret-like file in publishable path: {rel}")
            elif rel.startswith("output/"):
                # runtime — not for git; informational only via separate runtime check
                continue
    return offenders


def check_env_example() -> list[str]:
    offenders: list[str] = []
    example = ROOT / ".env.example"
    if not example.exists():
        return [".env.example missing (public template required)"]
    text = example.read_text(encoding="utf-8", errors="replace")
    if "TRADING_MODE=paper" not in text:
        offenders.append(".env.example: must set TRADING_MODE=paper")
    if "DHAN_ACCESS_TOKEN=" not in text:
        offenders.append(".env.example: missing DHAN_ACCESS_TOKEN placeholder")
    # Reject non-empty token assignments that look real (long opaque values)
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        m = re.match(r"^(DHAN_ACCESS_TOKEN|ADMIN_API_KEY)\s*=\s*(.+)$", line)
        if m and m.group(2).strip() and len(m.group(2).strip()) > 8:
            offenders.append(f".env.example: {m.group(1)} must be empty placeholder")
    return offenders


def check_high_confidence_secret_values() -> list[str]:
    """Scan every publishable text file without printing any discovered value."""
    offenders: list[str] = []
    for path in _iter_publishable_text_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT).as_posix()
        for label, pattern in HIGH_CONFIDENCE_SECRET_PATTERNS:
            if pattern.search(text):
                offenders.append(f"{rel}: possible {label}")
        if path.name != ".env.example":
            for match in SECRET_ASSIGNMENT.finditer(text):
                value = match.group(2).strip().strip("'\"").lower()
                if value and not any(fragment in value for fragment in PLACEHOLDER_FRAGMENTS):
                    offenders.append(f"{rel}: non-placeholder {match.group(1)} assignment")
            if CLIENT_ID_ASSIGNMENT.search(text):
                offenders.append(f"{rel}: numeric DHAN_CLIENT_ID assignment")
    return sorted(set(offenders))


def check_tracked_forbidden_files() -> list[str]:
    """When git exists, fail if a local-only artifact is tracked."""
    if not (ROOT / ".git").exists():
        return []
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return ["git ls-files failed during publish-set validation"]
    offenders: list[str] = []
    for raw in proc.stdout.decode("utf-8", errors="replace").split("\0"):
        rel = raw.replace("\\", "/")
        if not rel:
            continue
        lower = rel.lower()
        if lower.startswith("output/"):
            offenders.append(f"tracked runtime output: {rel}")
        elif lower == ".env" or (lower.startswith(".env.") and lower != ".env.example"):
            offenders.append(f"tracked environment secret file: {rel}")
        elif lower.endswith((".sqlite", ".sqlite3", ".db", ".xlsx", ".xls", ".pem", ".p12", ".pfx")):
            offenders.append(f"tracked private/runtime artifact: {rel}")
    return offenders


def check_gitignore_output() -> list[str]:
    gi = ROOT / ".gitignore"
    if not gi.exists():
        return [".gitignore missing"]
    text = gi.read_text(encoding="utf-8", errors="replace")
    offenders: list[str] = []
    if "output/" not in text:
        offenders.append(".gitignore must exclude output/")
    if ".env" not in text:
        offenders.append(".gitignore must exclude .env")
    if ".env.example" not in text and "!.env.example" not in text:
        offenders.append(".gitignore should keep .env.example trackable")
    return offenders


def main() -> int:
    sections = [
        ("order surfaces", check_order_surfaces),
        ("Dhan adapter", check_adapter_surface),
        ("paper gate", check_paper_gate),
        ("secret basenames", check_secret_basenames),
        ("secret values", check_high_confidence_secret_values),
        ("tracked publish set", check_tracked_forbidden_files),
        (".env.example", check_env_example),
        (".gitignore", check_gitignore_output),
    ]
    all_offenders: list[str] = []
    for name, fn in sections:
        found = fn()
        if found:
            print(f"[FAIL] {name}:")
            for item in found:
                print(f"  - {item}")
            all_offenders.extend(found)
        else:
            print(f"[OK]   {name}")

    if all_offenders:
        print(f"\nPublic-release safety gate FAILED ({len(all_offenders)} issue(s)).")
        return 1
    print("\nPublic-release safety gate PASSED (paper-only boundary intact).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

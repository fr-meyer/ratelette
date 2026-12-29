#!/usr/bin/env python3
"""Fail when active Ratelette surfaces regain the retired Nowistay tool bridge."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEARCH_ROOTS = ("src", "scripts", "tests", "docs", ".github")
TEXT_SUFFIXES = {
    ".py", ".sh", ".js", ".mjs", ".cjs", ".md", ".json", ".yaml", ".yml", ".toml",
}
THIS_FILE = Path(__file__).resolve()
LEGACY_ACRONYM = "m" + "cp"
DEPRECATED_CLI_ALIAS = "--nowistay-export"
DEPRECATED_CLI_ALIAS_PATHS = {
    Path("src/ratelette/cli.py"),
    Path("tests/test_cli.py"),
    Path("tests/test_nowistay_rest_boundary.py"),
}
FORBIDDEN = (
    LEGACY_ACRONYM,
    "openclaw-nowistay-readonly-call",
    "openclaw-readonly-tool-contract",
    "nowistay_export",
    "nowistay-export",
    "NOWISTAY_HELPER",
    "NOWISTAY_READONLY_SERVER",
    "RATELETTE_NOWISTAY_" + LEGACY_ACRONYM.upper() + "_SERVER",
    "required_" + LEGACY_ACRONYM + "_tool",
    "allowed_" + LEGACY_ACRONYM + "_tools",
    "nowistay__get_calendar_ari",
    "https://api.nowistay.com/" + LEGACY_ACRONYM,
)
failures: list[str] = []
for root_name in SEARCH_ROOTS:
    root = ROOT / root_name
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        relative_path = path.relative_to(ROOT)
        if path.resolve() == THIS_FILE or {"speculoos", "private"}.intersection(relative_path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="strict")
        if relative_path in DEPRECATED_CLI_ALIAS_PATHS:
            text = text.replace(DEPRECATED_CLI_ALIAS, "")
        folded = text.casefold()
        for fragment in FORBIDDEN:
            if fragment.casefold() in folded:
                failures.append(f"{path.relative_to(ROOT)}: forbidden legacy transport fragment")
                break

if failures:
    raise SystemExit("\n".join(failures))
print("Nowistay active surfaces are REST-only")

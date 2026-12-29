#!/usr/bin/env python3
"""Run the read-only six-month review with scheduler-visible failure status."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def configured_scope() -> dict[str, str]:
    """Check local inputs before starting even a custom review command."""
    listing = os.environ.get("RATELETTE_LISTING_ID", "")
    property_id = os.environ.get("RATELETTE_PROPERTY_ID", "")
    if any(not value or any(char.isspace() for char in value) for value in (listing, property_id)):
        raise ValueError("listing and property IDs required")
    if not property_id.isascii() or not property_id.isdecimal() or property_id.startswith("0"):
        raise ValueError("positive decimal property ID required")

    repo = Path(os.environ.get("RATELETTE_REPO_ROOT") or Path(__file__).resolve().parents[1])
    evidence = os.environ.get("RATELETTE_EVIDENCE_DIR")
    ranges = os.environ.get("RATELETTE_RANGES_FILE")
    if evidence:
        directory = repo / evidence
        if not directory.is_dir() or not os.access(directory, os.R_OK | os.X_OK):
            raise ValueError("evidence directory unavailable")
        ranges = ranges or str(Path(evidence) / "date-price-bands-v4.csv")
    if not ranges:
        raise ValueError("ranges location missing")
    path = repo / ranges
    if not path.is_file() or not os.access(path, os.R_OK) or not path.stat().st_size:
        raise ValueError("ranges file unavailable")
    return {
        "listing_id": listing,
        "property_id": property_id,
        "pms": os.environ.get("RATELETTE_PMS") or "channex",
    }


def checked_file(value: Any, *, root: Path, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} path missing")
    path = Path(value).expanduser().resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"{label} artifact missing or outside run root")
    return path


def read_json(path: Path, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} JSON invalid") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} JSON must be an object")
    return value


def checked_canary(
    summary: dict[str, Any], review: dict[str, Any], approval: dict[str, Any],
    *, root: Path, review_path: Path,
) -> None:
    path = checked_file(summary.get("provider_canary_path"), root=root, label="provider canary")
    if path.parent != review_path.parent.parent or path.name != "provider-canary.json":
        raise ValueError("provider canary comes from a different run")
    canary = read_json(path, label="provider canary")
    if (
        canary.get("schema_version") != "ratelette.provider_access_canary/v1"
        or canary.get("status") != "passed"
        or canary.get("mode") != "read-only"
        or canary.get("writes_enabled") is not False
        or canary.get("provider_writes_enabled") is not False
    ):
        raise ValueError("provider canary safety controls failed")
    window = review.get("window")
    if not isinstance(window, dict) or not isinstance(window.get("start"), str):
        raise ValueError("review window is missing")
    if summary.get("window") != window or approval.get("window") != window:
        raise ValueError("review windows differ")
    if canary.get("exact_dates") != [window["start"]]:
        raise ValueError("provider canary date differs from review")
    for key in ("listing_id", "property_id", "pms"):
        if (
            not isinstance(review.get(key), str) or not review[key].strip()
            or canary.get(key) != review[key] or approval.get(key) != review[key]
            or (key == "pms" and summary.get(key) != review[key])
        ):
            raise ValueError("provider canary scope differs from review")
    try:
        observed = datetime.fromisoformat(canary.get("observed_at"))
        generated = datetime.fromisoformat(review.get("generated_at"))
        now = datetime.now(timezone.utc)
        if observed.tzinfo is None or generated.tzinfo is None or not (
            generated <= observed <= now + timedelta(seconds=30)
            and now - observed <= timedelta(minutes=15)
        ):
            raise ValueError("provider canary is not from the current run")
        providers = canary.get("providers")
        if not isinstance(providers, dict) or set(providers) != {"nowistay", "pricelabs"}:
            raise ValueError("provider canary coverage failed")
        for provider in providers.values():
            if not isinstance(provider, dict) or provider.get("items") != 1:
                raise ValueError("provider canary coverage failed")
            timestamp = datetime.fromisoformat(provider.get("observed_at"))
            if timestamp.tzinfo is None or not (
                observed - timedelta(minutes=5) <= timestamp <= observed + timedelta(seconds=30)
            ):
                raise ValueError("provider canary observation is not fresh")
    except (TypeError, ValueError) as exc:
        raise ValueError("provider canary time or coverage verification failed") from exc


def checked_summary(stdout: str, *, root: Path, scope: dict[str, str]) -> str:
    try:
        summary = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("review command did not emit one JSON summary") from exc
    if not isinstance(summary, dict):
        raise ValueError("review summary must be an object")
    if (
        summary.get("mode") != "read-only"
        or summary.get("writes_enabled") is not False
        or summary.get("provider_writes_enabled") is not False
    ):
        raise ValueError("review summary write controls failed")

    review_path = checked_file(summary.get("review_path"), root=root, label="review")
    approval_path = checked_file(
        summary.get("approval_package_path"), root=root, label="approval package"
    )
    markdown_path = checked_file(summary.get("markdown_path"), root=root, label="markdown")
    whatsapp_path = checked_file(
        summary.get("whatsapp_summary_path"), root=root, label="WhatsApp summary"
    )
    if len({path.parent for path in (review_path, approval_path, markdown_path, whatsapp_path)}) != 1:
        raise ValueError("review artifacts come from different runs")
    review = read_json(review_path, label="review")
    approval = read_json(approval_path, label="approval package")
    if any(review.get(key) != expected for key, expected in scope.items()):
        raise ValueError("review scope differs from configuration")
    if review.get("schema_version") != "ratelette.six_month_review/v1":
        raise ValueError("review schema invalid")
    if approval.get("schema_version") != "ratelette.six_month_review_approval_package/v1":
        raise ValueError("approval package schema invalid")
    for label, artifact, mode in (
        ("review", review, "read-only"),
        ("approval package", approval, "review-only"),
    ):
        if (
            artifact.get("mode") != mode
            or artifact.get("writes_enabled") is not False
            or artifact.get("provider_writes_enabled") is not False
        ):
            raise ValueError(f"{label} write controls failed")
    checked_canary(summary, review, approval, root=root, review_path=review_path)
    if review.get("summary") != summary.get("review_summary"):
        raise ValueError("review summary does not match review artifact")
    if approval.get("summary") != summary.get("approval_summary"):
        raise ValueError("approval summary does not match approval artifact")
    text = whatsapp_path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("WhatsApp summary is empty")
    return text


def stop_process_group(child: subprocess.Popen[str]) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            pass
        try:
            child.communicate(timeout=3)
            return
        except subprocess.TimeoutExpired:
            continue
    for stream in (child.stdout, child.stderr):
        if stream is not None:
            stream.close()
    try:
        child.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--review-script",
        default=str(Path(__file__).with_name("six-month-review-readonly.sh")),
    )
    parser.add_argument("--timeout-seconds", type=int, default=840)
    args = parser.parse_args(argv)
    run_root = os.environ.get("RATELETTE_RUN_ROOT")
    if not run_root or not run_root.strip() or args.timeout_seconds < 1:
        print("URGENT — Ratelette read-only review failed: run root or timeout missing")
        return 1
    try:
        scope = configured_scope()
        root = Path(run_root).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        print("URGENT — Ratelette read-only review failed: invalid review configuration")
        return 1
    if not root.is_dir():
        print("URGENT — Ratelette read-only review failed: run root missing")
        return 1
    try:
        child = subprocess.Popen(
            [args.review_script],
            # The shell changes directory before using the run root.
            env={**os.environ, "RATELETTE_RUN_ROOT": str(root)},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError:
        print("URGENT — Ratelette read-only review failed: command unavailable")
        return 1
    try:
        stdout, _ = child.communicate(timeout=args.timeout_seconds)
    except subprocess.TimeoutExpired:
        stop_process_group(child)
        print("URGENT — Ratelette read-only review failed: command timed out")
        return 1
    if child.returncode == 78:
        print("URGENT — Ratelette provider access check failed: review generation stopped")
        return 1
    if child.returncode != 0:
        print(
            "URGENT — Ratelette read-only review failed: "
            f"review command exited {child.returncode}"
        )
        return 1
    try:
        message = checked_summary(stdout, root=root, scope=scope)
    except (OSError, UnicodeError, ValueError, RuntimeError):
        print("URGENT — Ratelette read-only review failed: safety or artifact verification")
        return 1
    print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())

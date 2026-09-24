#!/usr/bin/env python3
"""Run the Le Reubell read-only review with scheduler-visible failure status."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any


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


def checked_summary(stdout: str, *, root: Path) -> str:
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
        default=str(Path(__file__).with_name("le-reubell-six-month-review-readonly.sh")),
    )
    parser.add_argument("--timeout-seconds", type=int, default=840)
    args = parser.parse_args(argv)
    run_root = os.environ.get("RATELETTE_RUN_ROOT")
    if not run_root or args.timeout_seconds < 1:
        print("URGENT — Ratelette read-only review failed: run root or timeout missing")
        return 1
    root = Path(run_root).expanduser().resolve()
    if not root.is_dir():
        print("URGENT — Ratelette read-only review failed: run root missing")
        return 1
    try:
        child = subprocess.Popen(
            [args.review_script],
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
    if child.returncode != 0:
        print(
            "URGENT — Ratelette read-only review failed: "
            f"review command exited {child.returncode}"
        )
        return 1
    try:
        message = checked_summary(stdout, root=root)
    except (OSError, UnicodeError, ValueError, RuntimeError):
        print("URGENT — Ratelette read-only review failed: safety or artifact verification")
        return 1
    print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())

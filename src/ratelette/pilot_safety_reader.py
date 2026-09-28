"""Read one exact private pilot safety report without execution authority."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date
from decimal import InvalidOperation
from pathlib import Path
from typing import Any

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_package import (
    PilotPackageError, _loads, _private_file, _private_root,
)
from ratelette.safety_policy import PLAN_SAFETY_REPORT_SCHEMA, PlanSafetyPolicy

_HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)
_REPORT_KEYS = {
    "schema_version", "plan_id", "reference_date", "status",
    "approval_blocked", "blocking_codes", "policy", "summary", "issues",
}


class PilotSafetyReadError(ValueError):
    """Safe category only; never include private file paths or contents."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PrivatePilotSafetyReport:
    _report_json: bytes
    report_hash: str
    bound_plan_hash: str
    plan_id: str
    reference_date: str
    writes_enabled: bool = False
    provider_writes_enabled: bool = False

    def report(self) -> dict[str, Any]:
        """Return a fresh copy; the digest is not approval or send authority."""
        return json.loads(self._report_json)


def load_private_pilot_safety_report(
    *, root: str | Path, report_file: str,
    expected_report_hash: str, expected_plan_hash: str, expected_plan_id: str,
    expected_reference_date: str,
) -> PrivatePilotSafetyReport:
    """Require exact external references and private descriptor-anchored storage.

    The expected values must arrive through a separate trusted channel. A
    caller cannot attest a report by deriving them from the same file.
    """
    if (
        type(expected_report_hash) is not str
        or not _HASH.fullmatch(expected_report_hash)
        or type(expected_plan_hash) is not str
        or not _HASH.fullmatch(expected_plan_hash)
        or type(expected_plan_id) is not str
        or not expected_plan_id.strip()
        or type(expected_reference_date) is not str
    ):
        raise PilotSafetyReadError("safety-reference-invalid")
    try:
        if date.fromisoformat(expected_reference_date).isoformat() != expected_reference_date:
            raise ValueError()
    except ValueError:
        raise PilotSafetyReadError("safety-reference-invalid") from None
    try:
        root_fd = _private_root(root)
        try:
            raw = _private_file(root_fd, report_file)
        finally:
            os.close(root_fd)
    except (PilotPackageError, OSError, TypeError, ValueError):
        raise PilotSafetyReadError("safety-file-unsafe") from None
    try:
        report = _loads(raw)
        if (
            type(report) is not dict
            or set(report) != _REPORT_KEYS
            or report["schema_version"] != PLAN_SAFETY_REPORT_SCHEMA
            or report["plan_id"] != expected_plan_id
            or report["reference_date"] != expected_reference_date
            or report["status"] != "reviewable"
            or report["approval_blocked"] is not False
            or report["blocking_codes"] != []
            or report["issues"] != []
            or report["summary"] != {
                "issues": 0, "approval_blocked": 0, "counts": {},
            }
            or plan_hash(report) != expected_report_hash
        ):
            raise ValueError()
        policy = report["policy"]
        if (type(policy) is not dict
            or set(policy) != set(PlanSafetyPolicy().as_dict())
            or type(policy["near_term_days"]) is not int
            or type(policy["require_previous_state"]) is not bool
            or PlanSafetyPolicy(**policy).as_dict() != policy):
            raise ValueError()
        frozen = json.dumps(
            report, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        return PrivatePilotSafetyReport(
            frozen, expected_report_hash, expected_plan_hash,
            expected_plan_id, expected_reference_date,
        )
    except (UnicodeError, ValueError, TypeError, OverflowError, RecursionError, InvalidOperation):
        raise PilotSafetyReadError("safety-report-invalid") from None

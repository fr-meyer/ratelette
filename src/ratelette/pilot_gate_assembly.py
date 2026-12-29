"""Assemble an in-memory, read-only live gate report from one pilot observation.

The caller supplies trusted private safety and evidence inputs. This module
does not load paths, create a live write gate, reserve a journal, or send.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ratelette.approval_ledger import plan_hash
from ratelette.evidence.workspace import LocalEvidenceBundle
from ratelette.live_apply_gate import LIVE_APPLY_GATE_SCHEMA, build_live_apply_gate_report
from ratelette.pilot_before import PilotBeforeError, check_pilot_before
from ratelette.pilot_collection import CollectedPilotEvidence
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pricelabs_writer import PriceLabsClearFinalPriceKeepMinMaxBatch


class PilotGateAssemblyError(ValueError):
    """Safe category only; private evidence is never included in the message."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PreparedPilotGateReport:
    _report_json: bytes
    plan_hash: str
    collection_hash: str
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False

    def report(self) -> dict[str, Any]:
        """Return a fresh copy, with no send or owner-approval authority."""
        return json.loads(self._report_json)


def assemble_pilot_gate_report(
    *, package: PilotApprovalPackage,
    batch: PriceLabsClearFinalPriceKeepMinMaxBatch,
    before: CollectedPilotEvidence,
    safety_report: dict[str, Any],
    evidence_bundle: LocalEvidenceBundle,
    now: datetime | None = None,
) -> PreparedPilotGateReport:
    """Build the existing live gate report from exact frozen pilot inputs.

    The package must have been loaded against owner-supplied hashes through a
    separate trusted channel. The safety report and evidence bundle must have
    come from trusted private storage. This function does not authenticate
    either source and cannot substitute for the writer's fresh preflight.
    """
    try:
        current = now if now is not None else datetime.now(timezone.utc)
        if (type(current) is not datetime or current.tzinfo is None
            or current.utcoffset() is None or type(safety_report) is not dict
            or type(evidence_bundle) is not LocalEvidenceBundle):
            raise ValueError()
        before_check = check_pilot_before(
            package=package, batch=batch, before=before, now=current)
        plan, entry = package.plan(), package.approval_entry()
        verification = plan["pilot_verification_scope"]
        if (evidence_bundle.manifest.listing_id != batch.listing_id
            or evidence_bundle.manifest.property_id != verification["property_id"]
            or safety_report.get("schema_version") != "ratelette.plan_safety_report/v1"
            or safety_report.get("plan_id") != plan["id"]
            or safety_report.get("status") != "reviewable"
            or safety_report.get("approval_blocked") is not False
            or safety_report.get("blocking_codes") != []):
            raise ValueError()
        packet = before.as_dict()
        label = "collector:" + before_check.collection_hash
        report = build_live_apply_gate_report(
            plan,
            approval_entries=[entry],
            safety_report=safety_report,
            evidence_bundle=evidence_bundle,
            evidence_manifest_path=evidence_bundle.manifest.manifest_path,
            nowistay_state=packet["nowistay_state"],
            pricelabs_state=packet["pricelabs_state"],
            nowistay_state_path=label + ":nowistay",
            pricelabs_state_path=label + ":pricelabs",
            provider="pricelabs",
            pms=batch.pms,
            exact_listing=batch.listing_id,
            exact_dates=batch.dates(),
            after_snapshot_path=plan["pilot_scope"]["after_snapshot_path"],
            generated_at=current,
            reference_date=current.astimezone(timezone.utc).date(),
            max_evidence_age_days=0,
        )
        approved = report.get("approval", {}).get("entry")
        entry_data = entry.as_dict()
        expected_approval = {
            key: entry_data[key] for key in (
                "plan_id", "plan_hash", "approver", "decision",
                "decided_at", "evidence_refs")
        }
        if (report.get("schema_version") != LIVE_APPLY_GATE_SCHEMA
            or report.get("live_apply_ready") is not True
            or report.get("writes_enabled") is not False
            or report.get("provider_writes_enabled") is not False
            or report.get("blocking_codes") != []
            or report.get("plan", {}).get("hash") != before_check.plan_hash
            or report.get("approval", {}).get("approved") is not True
            or approved != expected_approval
            or plan_hash(plan) != before_check.plan_hash
            or report.get("provider_preflight", {}).get("ready") is not True):
            raise ValueError()
        return PreparedPilotGateReport(
            json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
            before_check.plan_hash, before_check.collection_hash)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError,
            RecursionError, PilotBeforeError):
        raise PilotGateAssemblyError("pilot-gate-assembly-blocked") from None

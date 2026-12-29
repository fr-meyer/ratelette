"""Bind prepared pilot inputs to one private journal intent without transport."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ratelette.pilot_collection import CollectedPilotEvidence
from ratelette.pilot_evidence_reader import PrivatePilotEvidenceBundle
from ratelette.pilot_exact_batch import build_pilot_exact_minmax_batch
from ratelette.pilot_gate_assembly import PreparedPilotGateReport
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pilot_private_gate_inputs import assemble_pilot_gate_from_private_inputs
from ratelette.pilot_safety_reader import PrivatePilotSafetyReport
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch, PriceLabsLiveWriteGate,
)


class PilotReservationError(ValueError):
    """Safe category only; no private provider data or paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotReservedIntent:
    handle: PilotExecutionHandle
    batch: PriceLabsClearFinalPriceKeepMinMaxBatch
    gate_report: PreparedPilotGateReport
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


def reserve_pilot_prepared_intent(
    *, package: PilotApprovalPackage, reason: str,
    before: CollectedPilotEvidence, safety: PrivatePilotSafetyReport,
    evidence: PrivatePilotEvidenceBundle, gate: PriceLabsLiveWriteGate,
    journal: PilotExecutionJournal, now: datetime | None = None,
) -> PilotReservedIntent:
    """Reserve exactly one plan after fresh read-only checks.

    The caller must authenticate package hashes, owner approval and the
    separately authorized live gate through a trusted channel. This source
    adapter cannot do so. A reservation consumes the plan even if later
    steps fail; it does not authorize dispatch, retry or provider contact.
    """
    try:
        current = now if now is not None else datetime.now(timezone.utc)
        if (type(package) is not PilotApprovalPackage
            or type(before) is not CollectedPilotEvidence
            or type(safety) is not PrivatePilotSafetyReport
            or type(evidence) is not PrivatePilotEvidenceBundle
            or type(gate) is not PriceLabsLiveWriteGate
            or type(journal) is not PilotExecutionJournal
            or type(current) is not datetime or current.tzinfo is None
            or current.utcoffset() is None):
            raise ValueError()
        plan, entry = package.plan(), package.approval_entry()
        batch = build_pilot_exact_minmax_batch(
            package=package, reason=reason)
        report = assemble_pilot_gate_from_private_inputs(
            package=package, batch=batch, before=before,
            safety=safety, evidence=evidence, now=current)
        report_data = report.report()
        if (gate.live_write_approved is not True
            or gate.plan_id != plan["id"]
            or gate.plan_hash != package.plan_hash
            or gate.approved_by != entry.approver
            or gate.approved_at != entry.decided_at
            or gate.approved_at > current
            or gate.approval_reference != "approval-ledger:" + package.plan_hash
            or gate.after_snapshot_path != plan["pilot_scope"]["after_snapshot_path"]
            or gate.exact_dates != batch.dates()
            or report.plan_hash != package.plan_hash
            or report.collection_hash != before.record_hash
            or report_data.get("live_apply_ready") is not True
            or report_data.get("blocking_codes") != []
            or report_data.get("writes_enabled") is not False
            or report_data.get("provider_writes_enabled") is not False
            or report_data.get("plan", {}).get("hash") != package.plan_hash
            or report_data.get("after_snapshot", {}).get("path")
                != gate.after_snapshot_path):
            raise ValueError()
    except Exception:
        raise PilotReservationError("reservation-input-blocked") from None
    try:
        handle = journal.reserve(
            batch=batch, gate=gate, approved_plan=plan,
            approval_entry=entry)
    except Exception:
        # A partial reservation is retained by the journal. Never erase it
        # or automatically retry, including under a new execution ID.
        raise PilotReservationError("reservation-journal-unresolved") from None
    return PilotReservedIntent(handle, batch, report)

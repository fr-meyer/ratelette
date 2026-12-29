"""One bounded reserved pilot sequence; source only, with no runtime entrypoint."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_after import (
    assess_pilot_after_restart,
    collect_and_archive_pilot_after,
)
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_before import check_pilot_before
from ratelette.pilot_collection import CollectedPilotEvidence, GcpPilotEvidenceCollector
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_monitor import assess_pilot_monitor
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pilot_reservation import PilotReservedIntent
from ratelette.pilot_writer_step import PilotWriterStepError, run_reserved_pilot_writer_step
from ratelette.pricelabs_writer import PriceLabsLiveWriteGate, PriceLabsOverrideWriter

_TERMINAL = {"accepted-unverified", "rejected", "unknown", "not-sent"}


class PilotSequenceError(ValueError):
    """Safe category only; never include private evidence or provider text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotSequenceAssessment:
    status: str
    journal_phase: str
    writer_outcome: str
    monitor_status: str | None = None
    manual_review_required: bool = True
    provider_verified: bool = False
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


def run_reserved_pilot_sequence(
    *, package: PilotApprovalPackage, reserved: PilotReservedIntent,
    before: CollectedPilotEvidence, journal: PilotExecutionJournal,
    boundary: JournalBoundPriceLabsTransport, writer: PriceLabsOverrideWriter,
    gate: PriceLabsLiveWriteGate, collector: GcpPilotEvidenceCollector,
    archive: PilotEvidenceArchive,
    before_after_collection: Callable[[], None] | None = None,
) -> PilotSequenceAssessment:
    """Attempt one reserved writer step, then one read-only after collection.

    The caller must authenticate the package, private gate inputs and separate
    exact live pilot approval through a trusted owner channel. This function
    cannot do that. It makes no retry, rollback or completion decision.
    """
    try:
        if (type(package) is not PilotApprovalPackage
            or type(reserved) is not PilotReservedIntent
            or type(before) is not CollectedPilotEvidence
            or type(journal) is not PilotExecutionJournal
            or type(boundary) is not JournalBoundPriceLabsTransport
            or type(writer) is not PriceLabsOverrideWriter
            or type(gate) is not PriceLabsLiveWriteGate
            or type(collector) is not GcpPilotEvidenceCollector
            or type(archive) is not PilotEvidenceArchive
            or boundary.journal is not journal
            or boundary.handle != reserved.handle
            or writer.transport is not boundary
            or writer.writes_enabled is not True
            or writer.local_fake_mode is not False
            or reserved.gate_report.plan_hash != package.plan_hash
            or reserved.handle.plan_hash != package.plan_hash
            or reserved.gate_report.collection_hash != before.record_hash
            or gate.execution_id != reserved.handle.execution_id):
            raise ValueError()
        plan = package.plan()
        if plan_hash(plan) != package.plan_hash:
            raise ValueError()
        admitted = check_pilot_before(
            package=package, batch=reserved.batch, before=before)
        verification = plan["pilot_verification_scope"]
        if (admitted.collection_hash != reserved.gate_report.collection_hash
            or admitted.plan_hash != reserved.handle.plan_hash
            or collector.listing_id != reserved.batch.listing_id
            or collector.pms != reserved.batch.pms
            or collector.property_id != verification["property_id"]
            or collector.currency != reserved.batch.overrides[0].currency
            or admitted.stay_date != reserved.batch.dates()[0]
            or journal.inspect(reserved.handle)["phase"] != "reserved"):
            raise ValueError()
    except Exception:
        raise PilotSequenceError("sequence-input-blocked") from None

    writer_outcome = "accepted-unverified"
    try:
        run_reserved_pilot_writer_step(
            reserved=reserved, journal=journal, boundary=boundary,
            writer=writer, gate=gate, approved_plan=plan)
    except PilotWriterStepError as error:
        writer_outcome = error.code
    except Exception:
        writer_outcome = "writer-outcome-needs-review"

    try:
        restart = assess_pilot_after_restart(
            archive=archive, journal=journal, handle=reserved.handle)
    except Exception:
        return PilotSequenceAssessment(
            "journal-unresolved", "unresolved", writer_outcome)
    if restart.journal_phase not in _TERMINAL:
        return PilotSequenceAssessment(
            "journal-unsealed", restart.journal_phase, writer_outcome)
    try:
        collect_and_archive_pilot_after(
            collector=collector, archive=archive, journal=journal,
            handle=reserved.handle, approved_plan=plan, before=before,
            before_collection=before_after_collection)
    except Exception:
        return PilotSequenceAssessment(
            "after-evidence-unresolved", restart.journal_phase, writer_outcome)
    try:
        monitor = assess_pilot_monitor(
            archive=archive, journal=journal, handle=reserved.handle)
    except Exception:
        return PilotSequenceAssessment(
            "monitor-unresolved", restart.journal_phase, writer_outcome)
    return PilotSequenceAssessment(
        "manual-review", restart.journal_phase, writer_outcome,
        monitor_status=monitor.status)

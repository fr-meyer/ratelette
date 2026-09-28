"""Single journal-bound writer step; source only, with no runtime entrypoint."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_gate_assembly import PreparedPilotGateReport
from ratelette.pilot_journal import PilotExecutionJournal, PilotJournalError, _canonical
from ratelette.pilot_reservation import PilotReservedIntent
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch, PriceLabsLiveWriteGate,
    PriceLabsOverrideWriter,
)


class PilotWriterStepError(ValueError):
    """Safe category only; never include a provider or private reader error."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotWriterStepResult:
    execution_id: str
    phase: str
    http_status: int
    provider_verified: bool = False
    live_pilot_complete: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    automation_ready: bool = False


def run_reserved_pilot_writer_step(
    *, reserved: PilotReservedIntent, journal: PilotExecutionJournal,
    boundary: JournalBoundPriceLabsTransport, writer: PriceLabsOverrideWriter,
    gate: PriceLabsLiveWriteGate, approved_plan: dict[str, Any],
) -> PilotWriterStepResult:
    """Invoke the existing writer once for an already reserved exact intent.

    The caller must authenticate the owner package and separate live approval
    through a trusted channel before calling. This function cannot do that.
    It does not create a writer, a transport, an approval, or a runtime route.
    A writer refusal before transport is sealed as not-sent. Any other error
    requires manual review; no retry or rollback is attempted.
    """
    try:
        if (type(reserved) is not PilotReservedIntent
            or type(reserved.batch) is not PriceLabsClearFinalPriceKeepMinMaxBatch
            or type(reserved.gate_report) is not PreparedPilotGateReport
            or type(journal) is not PilotExecutionJournal
            or type(boundary) is not JournalBoundPriceLabsTransport
            or type(writer) is not PriceLabsOverrideWriter
            or type(gate) is not PriceLabsLiveWriteGate
            or type(approved_plan) is not dict
            or boundary.journal is not journal
            or boundary.handle != reserved.handle
            or writer.transport is not boundary
            or writer.writes_enabled is not True
            or writer.local_fake_mode is not False
            or gate.execution_id != reserved.handle.execution_id
            or gate.plan_hash != reserved.handle.plan_hash
            or reserved.gate_report.plan_hash != reserved.handle.plan_hash
            or plan_hash(approved_plan) != reserved.handle.plan_hash):
            raise ValueError()
        saved = journal.inspect(reserved.handle)
        intent = saved["intent"]
        request = {"method": "POST", "path": reserved.batch.path(),
                   "body": reserved.batch.as_body()}
        if (saved["phase"] != "reserved"
            or _canonical(intent["request"]) != _canonical(request)
            or intent["plan_id"] != gate.plan_id
            or intent["approved_by"] != gate.approved_by
            or intent["approved_at"] != gate.approved_at.isoformat()
            or intent["approval_reference"] != gate.approval_reference
            or intent["scope"]["after_snapshot_path"] != gate.after_snapshot_path):
            raise ValueError()
        report = reserved.gate_report.report()
    except Exception:
        raise PilotWriterStepError("writer-step-input-blocked") from None

    try:
        result = writer.clear_final_price_keep_minmax(
            reserved.batch, gate=gate, live_gate_report=report,
            approved_plan=approved_plan)
    except Exception:
        # mark_not_sent itself atomically rejects a boundary whose request was
        # entered. A failed stop or a sent outcome is left for manual review.
        try:
            boundary.mark_not_sent()
        except Exception:
            raise PilotWriterStepError("writer-outcome-needs-review") from None
        raise PilotWriterStepError("writer-not-sent") from None

    try:
        saved = journal.inspect(reserved.handle)
        if (saved["phase"] != "accepted-unverified"
            or saved["receipt"]["http_status"] != result.status_code
            or type(result.status_code) is not int
            or not 200 <= result.status_code < 300
            or result.response is not None):
            raise ValueError()
    except (PilotJournalError, ValueError, TypeError, AttributeError,
            KeyError, RecursionError):
        raise PilotWriterStepError("writer-outcome-needs-review") from None
    return PilotWriterStepResult(
        execution_id=reserved.handle.execution_id,
        phase="accepted-unverified", http_status=result.status_code)

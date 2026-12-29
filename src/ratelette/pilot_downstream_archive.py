"""Seal supplied downstream observations for manual review only.

The caller authenticates the source and controls collection. This module has no
provider client and grants no write, replay, rollback, or completion authority.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from ratelette.pilot_archive import (
    PilotArchiveError, PilotEvidenceArchive, _digest, _freeze,
)
from ratelette.pilot_binding import _time
from ratelette.pilot_collection import CollectedPilotEvidence, _canonical, _freeze as _freeze_collection
from ratelette.pilot_downstream import assess_supplied_pilot_downstream
from ratelette.pilot_journal import (
    PilotExecutionHandle, PilotExecutionJournal, PilotJournalError, _MAX_RECORD_BYTES,
)

SCHEMA = "ratelette.pilot_downstream_archive/v1"
_FALSE = (
    "writes_enabled", "provider_writes_enabled", "source_authentication_proven",
    "automatic_retry_allowed", "rollback_authorized", "live_pilot_complete",
    "automation_ready", "changed_price_propagation_proven",
)
_KEYS = {
    "schema_version", "mode", "kind", "recorded_at", "execution_id",
    "plan_hash", "intent_hash", "journal_records_hash",
    "journal_storage_identity", "archive_storage_identity",
    "immediate_archive_hash", "attempt_marker_hash", "packet_hashes",
    "packets", "assessment", *_FALSE,
}


class PilotDownstreamArchiveError(ValueError):
    """Safe category only; no provider text or private paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotDownstreamEvidenceHandle:
    execution_id: str
    immediate_archive_hash: str
    attempt_marker_hash: str
    record_hash: str


@dataclass(frozen=True)
class PilotDownstreamArchiveState:
    evidence_handle: PilotDownstreamEvidenceHandle
    assessment_status: str
    blocking_codes: tuple[str, ...]
    manual_review_required: bool = True
    downstream_evidence_persisted: bool = True
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False
    changed_price_propagation_proven: bool = False


def _source(archive, journal, execution):
    if (type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(execution) is not PilotExecutionHandle):
        raise PilotDownstreamArchiveError("downstream-archive-input-invalid")
    try:
        saved = archive._journal(journal, execution)
        archive._separate_root(journal)
        attempt = archive.read_downstream_attempt_state(
            journal=journal, execution=execution)
        if attempt.status != "attempt-recorded" or attempt.marker_hash is None:
            raise ValueError()
        return saved, attempt
    except Exception:
        raise PilotDownstreamArchiveError("downstream-archive-source-unresolved") from None


def _name(execution):
    return "downstream_pair_" + execution.execution_id + ".json"


def _current_locked(archive, journal, execution, saved, attempt, root_fd):
    """Rebind the earlier read to immutable storage while holding both locks."""
    record, immediate = archive._read_record(
        root_fd, "archive_" + execution.execution_id + ".json")
    marker = archive._storage._read(
        root_fd, "downstream_attempt_" + execution.execution_id + ".json")
    if (immediate.record_hash != attempt.immediate_archive_hash
        or record["journal_records"] != saved
        or _digest(marker) != attempt.marker_hash):
        raise PilotDownstreamArchiveError("downstream-archive-source-unresolved")
    with journal._locked() as journal_fd:
        current = journal._records(journal_fd, execution)
        if current != (saved["intent"], saved["dispatch"], saved["receipt"]):
            raise PilotDownstreamArchiveError("downstream-archive-source-unresolved")
    return marker


def seal_supplied_pilot_downstream(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    execution: PilotExecutionHandle,
    pricelabs_followup: CollectedPilotEvidence,
    nowistay_followup: CollectedPilotEvidence,
) -> PilotDownstreamArchiveState:
    """Store exactly one checked two-packet pair after the one-use marker.

    A failed or partial file remains consumed. A caller may inspect an existing
    complete pair after restart, but this function never re-collects or retries.
    """
    saved, attempt = _source(archive, journal, execution)
    if (type(pricelabs_followup) is not CollectedPilotEvidence
        or type(nowistay_followup) is not CollectedPilotEvidence):
        raise PilotDownstreamArchiveError("downstream-archive-input-invalid")
    try:
        price = _freeze_collection(pricelabs_followup.as_dict())
        later = _freeze_collection(nowistay_followup.as_dict())
        assessment = assess_supplied_pilot_downstream(
            archive=archive, journal=journal, handle=execution,
            pricelabs_followup=pricelabs_followup,
            nowistay_followup=nowistay_followup)
        if assessment.immediate_archive_hash != attempt.immediate_archive_hash:
            raise ValueError()
        frozen_assessment = _freeze(asdict(assessment))
        record = _freeze({
            "schema_version": SCHEMA, "mode": "evidence-only",
            "kind": "downstream-pair",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "execution_id": execution.execution_id,
            "plan_hash": execution.plan_hash,
            "intent_hash": execution.intent_hash,
            "journal_records_hash": _digest(saved),
            "journal_storage_identity": list(journal._root_identity),
            "archive_storage_identity": list(archive._storage._root_identity),
            "immediate_archive_hash": attempt.immediate_archive_hash,
            "attempt_marker_hash": attempt.marker_hash,
            "packet_hashes": {
                "pricelabs": pricelabs_followup.record_hash,
                "nowistay": nowistay_followup.record_hash,
            },
            "packets": {"pricelabs": price, "nowistay": later},
            "assessment": frozen_assessment,
            **{key: False for key in _FALSE},
        })
        envelope = {"record": record, "record_hash": _digest(record)}
        if len(_canonical(envelope)) > _MAX_RECORD_BYTES:
            raise ValueError()
    except Exception:
        raise PilotDownstreamArchiveError("downstream-archive-packet-blocked") from None
    try:
        with archive._storage._locked() as root_fd:
            if archive._storage._read(root_fd, _name(execution), optional=True) is not None:
                raise PilotDownstreamArchiveError("downstream-archive-consumed")
            marker = _current_locked(
                archive, journal, execution, saved, attempt, root_fd)
            recorded_at = _time(record["recorded_at"])
            if (_time(marker["recorded_at"]) >= _time(price["collection_started_at"])
                or _time(later["collection_completed_at"]) > recorded_at
                or recorded_at > datetime.now(timezone.utc)):
                raise PilotDownstreamArchiveError("downstream-archive-packet-blocked")
            archive._storage._write_new(root_fd, _name(execution), envelope)
    except PilotDownstreamArchiveError:
        raise
    except PilotJournalError:
        raise PilotDownstreamArchiveError("downstream-archive-unresolved") from None
    handle = PilotDownstreamEvidenceHandle(
        execution.execution_id, attempt.immediate_archive_hash,
        attempt.marker_hash, envelope["record_hash"])
    return PilotDownstreamArchiveState(
        handle, assessment.status, assessment.blocking_codes)


def _read_bound_downstream(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    execution: PilotExecutionHandle,
):
    """Check storage integrity and binding only, without certifying a current match."""
    saved, attempt = _source(archive, journal, execution)
    try:
        with archive._storage._locked() as root_fd:
            marker = _current_locked(
                archive, journal, execution, saved, attempt, root_fd)
            envelope = archive._storage._read(root_fd, _name(execution))
        if set(envelope) != {"record", "record_hash"}:
            raise ValueError()
        record = envelope["record"]
        if (type(record) is not dict or set(record) != _KEYS
            or envelope["record_hash"] != _digest(record)
            or record["schema_version"] != SCHEMA
            or record["mode"] != "evidence-only"
            or record["kind"] != "downstream-pair"
            or record["execution_id"] != execution.execution_id
            or record["plan_hash"] != execution.plan_hash
            or record["intent_hash"] != execution.intent_hash
            or record["journal_records_hash"] != _digest(saved)
            or record["journal_storage_identity"] != list(journal._root_identity)
            or record["archive_storage_identity"] != list(archive._storage._root_identity)
            or record["immediate_archive_hash"] != attempt.immediate_archive_hash
            or record["attempt_marker_hash"] != attempt.marker_hash
            or any(record[key] is not False for key in _FALSE)
            or set(record["packet_hashes"]) != {"pricelabs", "nowistay"}
            or set(record["packets"]) != {"pricelabs", "nowistay"}):
            raise ValueError()
        price = CollectedPilotEvidence(_canonical(record["packets"]["pricelabs"]))
        later = CollectedPilotEvidence(_canonical(record["packets"]["nowistay"]))
        if (record["packet_hashes"]["pricelabs"] != price.record_hash
            or record["packet_hashes"]["nowistay"] != later.record_hash
            or _time(marker["recorded_at"]) >= _time(
                record["packets"]["pricelabs"]["collection_started_at"])
            or _time(record["packets"]["nowistay"]["collection_completed_at"])
               > _time(record["recorded_at"])
            or _time(record["recorded_at"]) > datetime.now(timezone.utc)):
            raise ValueError()
        handle = PilotDownstreamEvidenceHandle(
            execution.execution_id, attempt.immediate_archive_hash,
            attempt.marker_hash, envelope["record_hash"])
        return handle, record, price, later
    except Exception:
        raise PilotDownstreamArchiveError("downstream-archive-invalid") from None


def inspect_sealed_pilot_downstream(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    execution: PilotExecutionHandle,
) -> PilotDownstreamArchiveState:
    """Verify the retained pair and recompute its manual assessment after restart."""
    handle, record, price, later = _read_bound_downstream(
        archive=archive, journal=journal, execution=execution)
    try:
        assessment = assess_supplied_pilot_downstream(
            archive=archive, journal=journal, handle=execution,
            pricelabs_followup=price, nowistay_followup=later)
        if _freeze(asdict(assessment)) != record["assessment"]:
            raise ValueError()
        return PilotDownstreamArchiveState(
            handle, assessment.status, assessment.blocking_codes)
    except Exception:
        raise PilotDownstreamArchiveError("downstream-archive-invalid") from None

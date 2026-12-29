"""Classify sealed downstream pilot evidence after restart without provider access."""
from __future__ import annotations

from dataclasses import dataclass

from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_downstream_archive import (
    PilotDownstreamEvidenceHandle, inspect_sealed_pilot_downstream,
)
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal


class PilotDownstreamRestartError(ValueError):
    """Safe category only; never include private provider or storage text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotDownstreamRestartAssessment:
    execution_id: str
    status: str
    attempt_status: str
    evidence_handle: PilotDownstreamEvidenceHandle | None = None
    assessment_status: str | None = None
    blocking_codes: tuple[str, ...] = ()
    manual_review_required: bool = True
    downstream_evidence_persisted: bool = False
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False
    changed_price_propagation_proven: bool = False


def assess_pilot_downstream_restart(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    execution: PilotExecutionHandle,
) -> PilotDownstreamRestartAssessment:
    """Read one marker and optional pair; absence never authorizes collection.

    A partial, foreign, or inconsistent record blocks classification. A
    complete pair still requires manual review and grants no execution
    authority. This function never calls a provider or changes the journal.
    """
    if (type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(execution) is not PilotExecutionHandle):
        raise PilotDownstreamRestartError("downstream-restart-input-invalid")
    try:
        attempt = archive.read_downstream_attempt_state(
            journal=journal, execution=execution)
    except Exception:
        raise PilotDownstreamRestartError("downstream-restart-source-blocked") from None
    try:
        with archive._storage._locked() as root_fd:
            pair = archive._storage._read(
                root_fd, "downstream_pair_" + execution.execution_id + ".json",
                optional=True)
    except Exception:
        raise PilotDownstreamRestartError("downstream-restart-archive-blocked") from None
    if attempt.status == "no-local-downstream-attempt":
        if pair is not None:
            raise PilotDownstreamRestartError("downstream-restart-archive-blocked")
        return PilotDownstreamRestartAssessment(
            execution.execution_id, "no-local-downstream-attempt",
            attempt.status)
    if attempt.status != "attempt-recorded" or attempt.marker_hash is None:
        raise PilotDownstreamRestartError("downstream-restart-source-blocked")
    if pair is None:
        return PilotDownstreamRestartAssessment(
            execution.execution_id, "attempt-unresolved", attempt.status)
    try:
        sealed = inspect_sealed_pilot_downstream(
            archive=archive, journal=journal, execution=execution)
        if (sealed.evidence_handle.execution_id != execution.execution_id
            or sealed.evidence_handle.immediate_archive_hash
               != attempt.immediate_archive_hash
            or sealed.evidence_handle.attempt_marker_hash
               != attempt.marker_hash
            or sealed.downstream_evidence_persisted is not True):
            raise ValueError()
    except Exception:
        raise PilotDownstreamRestartError("downstream-restart-archive-blocked") from None
    return PilotDownstreamRestartAssessment(
        execution.execution_id, "archived-downstream-evidence",
        attempt.status, sealed.evidence_handle, sealed.assessment_status,
        sealed.blocking_codes, downstream_evidence_persisted=True)

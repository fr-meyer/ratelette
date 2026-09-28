"""Classify sealed pilot evidence for operator review without provider contact."""
from __future__ import annotations

from dataclasses import dataclass

from ratelette.pilot_after import assess_pilot_after_restart
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal


class PilotMonitorError(ValueError):
    """Safe category only; never return private provider or storage details."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotMonitorAssessment:
    status: str
    journal_phase: str
    manual_review_required: bool = True
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


def assess_pilot_monitor(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    handle: PilotExecutionHandle,
) -> PilotMonitorAssessment:
    """Inspect retained local evidence; every outcome remains manual review.

    An apparently matched after snapshot is evidence only. Provider causality,
    owner-channel authentication, pilot completion and unattended automation
    require separate checks and approvals. This function never collects again,
    sends, reserves, clears, retries or repairs a journal or archive.
    """
    if (type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(handle) is not PilotExecutionHandle):
        raise PilotMonitorError("monitor-input-invalid")
    try:
        after = assess_pilot_after_restart(
            archive=archive, journal=journal, handle=handle)
    except Exception:
        raise PilotMonitorError("monitor-local-evidence-unresolved") from None
    if after.status != "archived-after-evidence":
        return PilotMonitorAssessment(after.status, after.journal_phase)
    if after.evidence_handle is None or not after.attempt_recorded:
        raise PilotMonitorError("monitor-local-evidence-unresolved")
    try:
        packet = archive.inspect(journal=journal, handle=after.evidence_handle)
        verification = packet["verification"]
        recovery = packet["recovery"]
        if (type(verification) is not dict or type(recovery) is not dict
            or packet["journal_records"]["phase"] != after.journal_phase):
            raise ValueError()
        if after.journal_phase != "accepted-unverified":
            status = "transport-not-accepted"
        elif (verification.get("status") == "after-state-matched"
              and verification.get("after_state_matched") is True
              and verification.get("blocking_codes") == []
              and recovery.get("status") == "no-recovery-indicated"
              and recovery.get("verification_status") == "after-state-matched"
              and recovery.get("verification_blocking_codes") == []
              and recovery.get("blocking_codes") == []
              and recovery.get("review_candidate") is None
              and recovery.get("recovery_review_required") is False):
            status = "matched-evidence-manual-review"
        elif (verification.get("blocking_codes") == ["downstream-price-mismatch"]
              and recovery.get("status") == "recovery-review-needed"
              and recovery.get("verification_blocking_codes")
                  == ["downstream-price-mismatch"]
              and recovery.get("recovery_review_required") is True
              and type(recovery.get("review_candidate")) is dict
              and recovery["review_candidate"].get(
                  "requires_new_exact_owner_approval") is True
              and recovery["review_candidate"].get(
                  "requires_fresh_provider_readback") is True):
            status = "recovery-candidate-manual-review"
        else:
            status = "evidence-blocked-manual-review"
    except Exception:
        raise PilotMonitorError("monitor-archive-unresolved") from None
    return PilotMonitorAssessment(status, after.journal_phase)

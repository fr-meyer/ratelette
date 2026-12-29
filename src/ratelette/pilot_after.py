"""Collect and archive read-only after evidence for one sealed pilot execution."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_archive import PilotEvidenceArchive, PilotEvidenceHandle
from ratelette.pilot_before import _route
from ratelette.pilot_binding import (
    _packet, _time, archive_collected_pilot_pair,
)
from ratelette.pilot_collection import (
    CollectedPilotEvidence, GcpPilotEvidenceCollector,
)
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal

_TERMINAL = {"accepted-unverified", "rejected", "unknown", "not-sent"}


class PilotAfterEvidenceError(ValueError):
    """Safe category only; never include provider data or private paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotAfterEvidenceResult:
    evidence_handle: PilotEvidenceHandle
    recovered_existing: bool
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


@dataclass(frozen=True)
class PilotAfterRestartAssessment:
    status: str
    journal_phase: str
    evidence_handle: PilotEvidenceHandle | None = None
    attempt_recorded: bool = False
    manual_review_required: bool = True
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


def assess_pilot_after_restart(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    handle: PilotExecutionHandle,
) -> PilotAfterRestartAssessment:
    """Classify local after evidence after a crash without provider contact.

    A missing marker or archive never proves that transport was not sent, that
    collection did not start, or that another read or write is safe. Every
    outcome requires manual review and grants no execution authority.
    """
    if (type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(handle) is not PilotExecutionHandle):
        raise PilotAfterEvidenceError("after-restart-input-invalid")
    try:
        saved = journal.inspect(handle)
    except Exception:
        raise PilotAfterEvidenceError("after-restart-journal-unresolved") from None
    phase = saved["phase"]
    if phase not in _TERMINAL or saved["receipt"] is None:
        return PilotAfterRestartAssessment(
            status="journal-unsealed", journal_phase=phase)
    try:
        evidence, attempted = archive.read_after_attempt_state(
            journal=journal, execution=handle)
    except Exception:
        raise PilotAfterEvidenceError("after-restart-archive-blocked") from None
    if evidence is not None:
        return PilotAfterRestartAssessment(
            status="archived-after-evidence", journal_phase=phase,
            evidence_handle=evidence, attempt_recorded=attempted)
    if attempted:
        return PilotAfterRestartAssessment(
            status="attempt-unresolved", journal_phase=phase,
            attempt_recorded=True)
    return PilotAfterRestartAssessment(
        status="no-local-after-evidence", journal_phase=phase)


def collect_and_archive_pilot_after(
    *, collector: GcpPilotEvidenceCollector, archive: PilotEvidenceArchive,
    journal: PilotExecutionJournal, handle: PilotExecutionHandle,
    approved_plan: dict, before: CollectedPilotEvidence,
    before_collection: Callable[[], None] | None = None,
) -> PilotAfterEvidenceResult:
    """Read after state only for a sealed execution, then bind it into the archive.

    A previously sealed archive is returned without a second provider read.
    Neither a successful archive nor an absent one grants send or retry authority.
    The caller remains responsible for owner authentication and the original
    execution; this function has no transport or journal mutation path.
    """
    if (type(collector) is not GcpPilotEvidenceCollector
        or type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(handle) is not PilotExecutionHandle
        or type(approved_plan) is not dict
        or type(before) is not CollectedPilotEvidence):
        raise PilotAfterEvidenceError("after-input-invalid")
    try:
        if plan_hash(approved_plan) != handle.plan_hash:
            raise ValueError()
    except Exception:
        raise PilotAfterEvidenceError("after-input-invalid") from None
    try:
        saved = journal.inspect(handle)
    except Exception:
        raise PilotAfterEvidenceError("after-journal-unresolved") from None
    if saved["phase"] not in _TERMINAL or saved["receipt"] is None:
        raise PilotAfterEvidenceError("after-journal-unresolved")
    try:
        intent = saved["intent"]
        scope = intent["scope"]
        dates = scope["exact_dates"]
        verification = approved_plan["pilot_verification_scope"]
        request = intent["request"]["body"]["overrides"]
        if (type(dates) is not list or len(dates) != 1
            or type(request) is not list or len(request) != 1
            or type(verification) is not dict):
            raise ValueError()
        stay_date, property_id, currency = (
            dates[0], verification["property_id"], request[0]["currency"])
        if (type(stay_date) is not str or type(property_id) is not str
            or type(currency) is not str
            or (collector.listing_id, collector.pms, collector.property_id,
                collector.currency) != (
                scope["listing_id"], scope["pms"], property_id, currency)):
            raise ValueError()
        expected_scope = {
            "listing_id": scope["listing_id"], "pms": scope["pms"],
            "property_id": property_id, "currency": currency,
            "stay_date": stay_date,
        }
        before_data, started, completed = _packet(
            before, phase="before", expected_scope=expected_scope)
        boundary = _time(
            saved["dispatch"]["recorded_at"] if saved["dispatch"] is not None
            else saved["receipt"]["recorded_at"])
        if completed > boundary:
            raise ValueError()
        _route(before_data, listing=scope["listing_id"], pms=scope["pms"],
               property_id=property_id, day=stay_date,
               started=started, completed=completed)
    except Exception:
        raise PilotAfterEvidenceError("after-input-invalid") from None
    try:
        existing = archive.find_sealed_handle(journal=journal, execution=handle)
        if existing is not None:
            packet = archive.inspect(journal=journal, handle=existing)
            if packet["collection_records"]["before"]["record_hash"] != before.record_hash:
                raise PilotAfterEvidenceError("after-archive-blocked")
            return PilotAfterEvidenceResult(existing, recovered_existing=True)
    except PilotAfterEvidenceError:
        raise
    except Exception:
        raise PilotAfterEvidenceError("after-archive-blocked") from None
    try:
        if before_collection is not None:
            before_collection()
        archive.reserve_after_collection_attempt(journal=journal, execution=handle)
    except Exception:
        raise PilotAfterEvidenceError("after-archive-blocked") from None
    try:
        # A durable attempt marker can wait/fsync after the first owner check.
        if before_collection is not None:
            before_collection()
        after = collector.collect(stay_date=stay_date, phase="after")
    except Exception:
        raise PilotAfterEvidenceError("after-collection-unavailable") from None
    try:
        evidence = archive_collected_pilot_pair(
            archive=archive, journal=journal, handle=handle,
            approved_plan=approved_plan, before=before, after=after)
        return PilotAfterEvidenceResult(evidence, recovered_existing=False)
    except Exception:
        raise PilotAfterEvidenceError("after-archive-blocked") from None

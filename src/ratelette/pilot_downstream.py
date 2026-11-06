"""Assess a supplied later pilot observation against sealed immediate evidence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ratelette.pilot_after import assess_pilot_after_restart
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_before import _route
from ratelette.pilot_binding import _packet, _time
from ratelette.pilot_collection import CollectedPilotEvidence, LEGACY_SCHEMA
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal
from ratelette.pilot_verification import SCHEMA as VERIFICATION_SCHEMA
from ratelette.pilot_verification import build_pilot_readback_report


class PilotDownstreamError(ValueError):
    """Safe category only; never include provider or private storage text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotDownstreamAssessment:
    execution_id: str
    status: str
    verification_status: str
    blocking_codes: tuple[str, ...]
    immediate_archive_hash: str
    pricelabs_record_hash: str
    nowistay_record_hash: str
    manual_review_required: bool = True
    downstream_evidence_persisted: bool = False
    changed_price_propagation_proven: bool = False
    source_authentication_proven: bool = False
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


def assess_supplied_pilot_downstream(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    handle: PilotExecutionHandle, pricelabs_followup: CollectedPilotEvidence,
    nowistay_followup: CollectedPilotEvidence,
) -> PilotDownstreamAssessment:
    """Check two sequential later read-only packets without collection or persistence.

    The caller must authenticate the collector and retain both packets
    separately. Even a matched candidate grants no execution,
    propagation, retry, rollback or pilot-completion authority.
    """
    if (type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(handle) is not PilotExecutionHandle
        or type(pricelabs_followup) is not CollectedPilotEvidence
        or type(nowistay_followup) is not CollectedPilotEvidence):
        raise PilotDownstreamError("downstream-input-invalid")
    try:
        immediate = assess_pilot_after_restart(
            archive=archive, journal=journal, handle=handle)
        if (immediate.status != "archived-after-evidence"
            or immediate.journal_phase != "accepted-unverified"
            or immediate.evidence_handle is None
            or immediate.attempt_recorded is not True):
            raise ValueError()
        packet = archive.inspect(
            journal=journal, handle=immediate.evidence_handle)
    except Exception:
        raise PilotDownstreamError("downstream-source-unresolved") from None
    try:
        intent = packet["journal_records"]["intent"]
        plan = packet["approved_plan"]
        scope = intent["scope"]
        date = scope["exact_dates"][0]
        property_id = plan["pilot_verification_scope"]["property_id"]
        currency = intent["request"]["body"]["overrides"][0]["currency"]
        expected = {
            "listing_id": scope["listing_id"], "pms": scope["pms"],
            "property_id": property_id, "currency": currency,
            "stay_date": date,
        }
        price_packet, price_start, price_end = _packet(
            pricelabs_followup, phase="after", expected_scope=expected)
        nowistay_packet, ns_start, ns_end = _packet(
            nowistay_followup, phase="after", expected_scope=expected)
        previous_end = _time(
            packet["collection_records"]["after"]["collection_completed_at"])
        if not (previous_end < price_start <= price_end < ns_start <= ns_end
                <= datetime.now(timezone.utc)):
            raise ValueError()
        for observed, started, completed in (
            (price_packet, price_start, price_end),
            (nowistay_packet, ns_start, ns_end),
        ):
            _route(
                observed, listing=scope["listing_id"], pms=scope["pms"],
                property_id=property_id, day=date,
                started=started, completed=completed)
    except Exception:
        raise PilotDownstreamError("downstream-packet-blocked") from None
    try:
        snapshots = packet["normalized_snapshots"]
        report = build_pilot_readback_report(
            journal=journal, handle=handle, approved_plan=plan,
            pricelabs_before=snapshots["pricelabs_before"],
            nowistay_before=snapshots["nowistay_before"],
            pricelabs_after=price_packet["pricelabs_state"],
            nowistay_after=nowistay_packet["nowistay_state"],
            override_after=price_packet["override_state"],
            nowistay_sources={
                "before": (
                    "nowistay-readonly"
                    if packet["collection_records"]["before"]["schema_version"]
                    == LEGACY_SCHEMA
                    else "nowistay-public-rest"
                ),
                "after": "nowistay-public-rest",
            })
        codes = report["blocking_codes"]
        if (report["schema_version"] != VERIFICATION_SCHEMA
            or report["mode"] != "evidence-only"
            or report["status"] not in ("blocked", "after-state-matched")
            or type(codes) is not list
            or any(type(code) is not str for code in codes)
            or any(report[key] is not False for key in (
                "writes_enabled", "provider_writes_enabled",
                "automatic_retry_allowed", "live_pilot_complete",
                "automation_ready", "changed_price_propagation_proven"))
            or (report["status"] == "after-state-matched") != (codes == [])):
            raise ValueError()
    except Exception:
        raise PilotDownstreamError("downstream-assessment-unresolved") from None
    return PilotDownstreamAssessment(
        execution_id=handle.execution_id,
        status=("matched-candidate-manual-review"
                if report["status"] == "after-state-matched"
                else "blocked-manual-review"),
        verification_status=report["status"],
        blocking_codes=tuple(codes),
        immediate_archive_hash=immediate.evidence_handle.record_hash,
        pricelabs_record_hash=pricelabs_followup.record_hash,
        nowistay_record_hash=nowistay_followup.record_hash)

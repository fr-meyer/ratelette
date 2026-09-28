"""Classify sealed pilot evidence for operator review without provider contact."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ratelette.pilot_after import assess_pilot_after_restart
from ratelette.pilot_archive import PilotEvidenceArchive, _digest
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal
from ratelette.pilot_verification import _money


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


_VERIFICATION_BLOCKED_KEYS = {
    "schema_version", "checked_at", "mode", "status", "blocking_codes",
    "writes_enabled", "provider_writes_enabled", "automatic_retry_allowed",
    "live_pilot_complete", "automation_ready", "after_state_matched",
    "downstream_price_change_observed", "changed_price_propagation_proven",
}
_VERIFICATION_MATCHED_KEYS = _VERIFICATION_BLOCKED_KEYS | {
    "classification", "restrictions_unchanged", "scope", "currency",
    "execution_id", "plan_hash", "intent_hash", "snapshot_hashes",
    "pricelabs_readback_classification", "expected_nightly_price",
    "before_nightly_price", "observed_nightly_price",
}
_RECOVERY_CANDIDATE_KEYS = {
    "schema_version", "checked_at", "mode", "status", "blocking_codes",
    "recovery_review_required", "review_candidate", "writes_enabled",
    "provider_writes_enabled", "rollback_authorized", "automatic_rollback_allowed",
    "automatic_retry_allowed", "live_pilot_complete", "automation_ready",
    "execution_id", "plan_hash", "intent_hash", "transport_phase",
    "verification_status", "verification_blocking_codes", "scope", "currency",
    "snapshot_hashes",
}
_RECOVERY_MATCHED_KEYS = _RECOVERY_CANDIDATE_KEYS
_CANDIDATE_KEYS = {
    "operation", "scope", "currency", "min_price", "max_price",
    "update_children", "fixed_final_price", "before_override_hash",
    "current_override_hash", "requires_fresh_provider_readback",
    "requires_new_exact_owner_approval",
}
_REPORT_FALSE_FLAGS = (
    "writes_enabled", "provider_writes_enabled", "automatic_retry_allowed",
    "live_pilot_complete", "automation_ready",
)


def _complete_matched_evidence(packet, verification, recovery, handle):
    """Require consistent matched reports before giving that operator label."""
    if (set(verification) != _VERIFICATION_MATCHED_KEYS
        or set(recovery) != _RECOVERY_MATCHED_KEYS
        or verification["schema_version"] != "ratelette.pilot_readback_verification/v1"
        or recovery["schema_version"] != "ratelette.pilot_recovery_assessment/v1"
        or verification["mode"] != "evidence-only"
        or recovery["mode"] != "evidence-only"
        or verification["status"] != "after-state-matched"
        or recovery["verification_status"] != "after-state-matched"
        or verification["after_state_matched"] is not True
        or verification["blocking_codes"] != []
        or recovery["verification_blocking_codes"] != []
        or recovery["blocking_codes"] != []
        or verification["restrictions_unchanged"] is not True
        or verification["changed_price_propagation_proven"] is not False
        or recovery["status"] != "no-recovery-indicated"
        or recovery["recovery_review_required"] is not False
        or recovery["review_candidate"] is not None
        or recovery["rollback_authorized"] is not False
        or recovery["automatic_rollback_allowed"] is not False
        or recovery["transport_phase"] != "accepted-unverified"
        or any(report[key] is not False for report in (verification, recovery)
               for key in _REPORT_FALSE_FLAGS)
        or any(report[key] != getattr(handle, key)
               for report in (verification, recovery)
               for key in ("execution_id", "plan_hash", "intent_hash"))):
        return False
    intent = packet["journal_records"]["intent"]
    scope = intent["scope"]
    expected_scope = {
        "listing_id": scope["listing_id"], "pms": scope["pms"],
        "property_id": packet["approved_plan"]["pilot_verification_scope"]["property_id"],
        "stay_date": scope["exact_dates"][0],
    }
    hashes = packet["snapshot_hashes"]
    recovery_hashes = {key: hashes[key] for key in (
        "pricelabs_before", "nowistay_before", "pricelabs_after",
        "nowistay_after", "override_before", "override_after")}
    verification_hashes = {
        name: hashes[key] for name, key in (
            ("pricelabs-before", "pricelabs_before"),
            ("nowistay-before", "nowistay_before"),
            ("pricelabs-after", "pricelabs_after"),
            ("nowistay-after", "nowistay_after"),
            ("overrides-after", "override_after"),
        )
    }
    expected_currency = intent["request"]["body"]["overrides"][0]["currency"]
    before = Decimal(verification["before_nightly_price"])
    observed = Decimal(verification["observed_nightly_price"])
    expected = Decimal(verification["expected_nightly_price"])
    changed = before != observed
    return (
        verification["scope"] == recovery["scope"] == expected_scope
        and verification["currency"] == recovery["currency"] == expected_currency
        and verification["snapshot_hashes"] == verification_hashes
        and recovery["snapshot_hashes"] == recovery_hashes
        and verification["downstream_price_change_observed"] is changed
        and verification["classification"] == (
            "price-change-observed" if changed else "unchanged-price-rehearsal")
        and verification["pricelabs_readback_classification"] in (
            "minmax-only-verified", "floor-clamp-verified")
        and expected == observed
        and all(value.is_finite() and value > 0
                for value in (before, observed, expected))
    )


def _candidate_prices_match(packet, candidate, scope, currency, hashes):
    """Bind proposed bounds to the authenticated original override row."""
    try:
        before = packet["normalized_snapshots"]["override_before"]
        if (type(before) is not dict
            or _digest(before) != hashes["override_before"]
            or before["schema_version"] != "ratelette.pricelabs.override_readback/v1"
            or before["listing_id"] != scope["listing_id"]
            or before["pms"] != scope["pms"]
            or before["property_id"] != scope["property_id"]
            or before["currency"] != currency
            or type(before["overrides"]) is not list
            or len(before["overrides"]) != 1
            or type(before["overrides"][0]) is not dict):
            return False
        row = before["overrides"][0]
        if (row["date"] != scope["stay_date"]
            or row["min_price_type"] != "fixed"
            or row["max_price_type"] != "fixed"
            or type(candidate["min_price"]) is not str
            or type(candidate["max_price"]) is not str):
            return False
        minimum, maximum = _money(row["min_price"]), _money(row["max_price"])
        proposed_min = _money(candidate["min_price"])
        proposed_max = _money(candidate["max_price"])
        applied = packet["journal_records"]["intent"]["request"]["body"]["overrides"][0]
        return (
            minimum <= maximum
            and proposed_min <= proposed_max
            and candidate["min_price"] == str(minimum)
            and candidate["max_price"] == str(maximum)
            and (minimum != _money(applied["min_price"])
                 or maximum != _money(applied["max_price"]))
        )
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return False


def _complete_recovery_candidate(packet, verification, recovery, handle):
    """Classify only the exact, mutually consistent report shape we know."""
    if (set(verification) != _VERIFICATION_BLOCKED_KEYS
        or set(recovery) != _RECOVERY_CANDIDATE_KEYS
        or verification["schema_version"] != "ratelette.pilot_readback_verification/v1"
        or recovery["schema_version"] != "ratelette.pilot_recovery_assessment/v1"
        or verification["mode"] != "evidence-only"
        or recovery["mode"] != "evidence-only"
        or verification["status"] != "blocked"
        or recovery["verification_status"] != "blocked"
        or verification["blocking_codes"] != ["downstream-price-mismatch"]
        or recovery["verification_blocking_codes"] != ["downstream-price-mismatch"]
        or recovery["blocking_codes"] != []
        or verification["after_state_matched"] is not False
        or verification["downstream_price_change_observed"] is not False
        or verification["changed_price_propagation_proven"] is not False
        or recovery["status"] != "recovery-review-needed"
        or recovery["recovery_review_required"] is not True
        or recovery["rollback_authorized"] is not False
        or recovery["automatic_rollback_allowed"] is not False
        or recovery["transport_phase"] != "accepted-unverified"
        or any(report[key] is not False for report in (verification, recovery)
               for key in _REPORT_FALSE_FLAGS)
        or any(recovery[key] != getattr(handle, key)
               for key in ("execution_id", "plan_hash", "intent_hash"))):
        return False
    candidate = recovery["review_candidate"]
    if type(candidate) is not dict or set(candidate) != _CANDIDATE_KEYS:
        return False
    intent = packet["journal_records"]["intent"]
    scope = intent["scope"]
    expected_scope = {
        "listing_id": scope["listing_id"], "pms": scope["pms"],
        "property_id": packet["approved_plan"]["pilot_verification_scope"]["property_id"],
        "stay_date": scope["exact_dates"][0],
    }
    hashes = packet["snapshot_hashes"]
    expected_hashes = {key: hashes[key] for key in (
        "pricelabs_before", "nowistay_before", "pricelabs_after",
        "nowistay_after", "override_before", "override_after")}
    return (
        recovery["scope"] == expected_scope
        and candidate["scope"] == expected_scope
        and recovery["currency"] == candidate["currency"]
            == intent["request"]["body"]["overrides"][0]["currency"]
        and recovery["snapshot_hashes"] == expected_hashes
        and candidate["before_override_hash"] == hashes["override_before"]
        and candidate["current_override_hash"] == hashes["override_after"]
        and candidate["operation"] == "restore-existing-minmax-only"
        and _candidate_prices_match(
            packet, candidate, expected_scope, recovery["currency"], hashes)
        and candidate["update_children"] is False
        and candidate["fixed_final_price"] is None
        and candidate["requires_fresh_provider_readback"] is True
        and candidate["requires_new_exact_owner_approval"] is True
    )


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
        elif _complete_matched_evidence(packet, verification, recovery, handle):
            status = "matched-evidence-manual-review"
        elif _complete_recovery_candidate(packet, verification, recovery, handle):
            status = "recovery-candidate-manual-review"
        else:
            status = "evidence-blocked-manual-review"
    except Exception:
        raise PilotMonitorError("monitor-archive-unresolved") from None
    return PilotMonitorAssessment(status, after.journal_phase)

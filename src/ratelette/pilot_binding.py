"""Bind two collected pilot observations to one sealed journal execution.

Evidence assembly only: no provider call, transport, approval creation or retry.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_archive import PilotEvidenceArchive, PilotEvidenceHandle
from ratelette.pilot_collection import (
    CollectedPilotEvidence,
    LEGACY_SCHEMA as LEGACY_COLLECTION_SCHEMA,
    SCHEMA as COLLECTION_SCHEMA,
    _canonical,
    _digest,
)
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal, PilotJournalError

_PACKET_KEYS = {
    "schema_version", "mode", "phase", "scope", "collection_started_at",
    "collection_completed_at", "nowistay_state", "pricelabs_state",
    "override_state", "source_snapshots", "provenance", "snapshot_hashes",
    "writes_enabled", "provider_writes_enabled", "source_authentication_proven",
    "live_pilot_complete", "automatic_retry_allowed", "rollback_authorized",
    "automation_ready",
}
_FALSE_FLAGS = {
    "writes_enabled", "provider_writes_enabled", "source_authentication_proven",
    "live_pilot_complete", "automatic_retry_allowed", "rollback_authorized",
    "automation_ready",
}
_HASHED_FIELDS = {
    "pricelabs": ("source_snapshots", "pricelabs"),
    "nowistay": ("source_snapshots", "nowistay"),
    "pricelabs_state": ("pricelabs_state",),
    "nowistay_state": ("nowistay_state",),
    "override_state": ("override_state",),
}
_TERMINAL = {"accepted-unverified", "rejected", "unknown", "not-sent"}
_COLLECTION_META = ("schema_version", "mode", "phase", "scope",
                    "collection_started_at", "collection_completed_at",
                    "provenance", "snapshot_hashes")
_COLLECTION_AUTHORITY = (
    "writes_enabled", "provider_writes_enabled", "source_authentication_proven",
    "live_pilot_complete", "automatic_retry_allowed", "rollback_authorized",
    "automation_ready",
)


def _collection_record(data: dict[str, Any], record_hash: str) -> dict[str, Any]:
    retained = (*_COLLECTION_META, *_COLLECTION_AUTHORITY)
    return {**{key: data[key] for key in retained}, "record_hash": record_hash}



class PilotBindingError(ValueError):
    """Safe category only; never include source or provider text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError()
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError()
    return stamp


def _packet(
    value: CollectedPilotEvidence, *, phase: str, expected_scope: dict[str, str],
    allow_legacy_archive: bool = False,
) -> tuple[dict[str, Any], datetime, datetime]:
    """Live checks require current evidence. Only a sealed archive may import v1."""
    try:
        if type(value) is not CollectedPilotEvidence or not isinstance(value._data, bytes):
            raise ValueError()
        if len(value._data) > 1_048_576:
            raise ValueError()
        data = value.as_dict()
        if (not isinstance(data, dict) or set(data) != _PACKET_KEYS
            or (data["schema_version"] != COLLECTION_SCHEMA
                and not (allow_legacy_archive and data["schema_version"] == LEGACY_COLLECTION_SCHEMA))
            or data["mode"] != "read-only"
            or data["phase"] != phase or data["scope"] != expected_scope
            or any(data[key] is not False for key in _FALSE_FLAGS)
            or hashlib.sha256(_canonical(data)).hexdigest() != value.record_hash):
            raise ValueError()
        started, completed = _time(data["collection_started_at"]), _time(data["collection_completed_at"])
        if started > completed:
            raise ValueError()
        if (not isinstance(data["source_snapshots"], dict)
            or set(data["source_snapshots"]) != {"pricelabs", "nowistay"}
            or not isinstance(data["provenance"], dict)
            or set(data["provenance"]) != {"pricelabs", "nowistay"}
            or not isinstance(data["snapshot_hashes"], dict)
            or set(data["snapshot_hashes"]) != set(_HASHED_FIELDS)):
            raise ValueError()
        for key, path in _HASHED_FIELDS.items():
            field = data
            for segment in path:
                field = field[segment]
            if not isinstance(field, dict) or not field or _digest(field) != data["snapshot_hashes"][key]:
                raise ValueError()
        for key in ("pricelabs_state", "nowistay_state", "override_state"):
            observed = _time(data[key]["observed_at"])
            if not started <= observed <= completed:
                raise ValueError()
        return data, started, completed
    except (KeyError, TypeError, ValueError, OverflowError, UnicodeError, RecursionError):
        raise PilotBindingError("collection-packet-invalid") from None


def archive_collected_pilot_pair(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    handle: PilotExecutionHandle, approved_plan: dict[str, Any],
    before: CollectedPilotEvidence, after: CollectedPilotEvidence,
) -> PilotEvidenceHandle:
    """Persist a bound pair; returns only an evidence handle, never execution authority."""
    if (type(archive) is not PilotEvidenceArchive or type(journal) is not PilotExecutionJournal
        or type(handle) is not PilotExecutionHandle or not isinstance(approved_plan, dict)):
        raise PilotBindingError("binding-input-invalid")
    try:
        saved = journal.inspect(handle)
    except (PilotJournalError, RecursionError):
        raise PilotBindingError("journal-unresolved") from None
    if saved["phase"] not in _TERMINAL:
        raise PilotBindingError("journal-unresolved")
    intent, dispatch, receipt = saved["intent"], saved["dispatch"], saved["receipt"]
    try:
        if plan_hash(approved_plan) != handle.plan_hash or intent["plan_hash"] != handle.plan_hash:
            raise ValueError()
        scope = intent["scope"]
        dates = scope["exact_dates"]
        verification_scope = approved_plan["pilot_verification_scope"]
        if (not isinstance(dates, list) or len(dates) != 1
            or not isinstance(verification_scope, dict)
            or verification_scope.get("price_basis") != "nightly"):
            raise ValueError()
        property_id = verification_scope["property_id"]
        currency = intent["request"]["body"]["overrides"][0]["currency"]
        expected = {
            "listing_id": scope["listing_id"], "pms": scope["pms"],
            "property_id": property_id, "currency": currency, "stay_date": dates[0],
        }
        before_data, before_start, before_end = _packet(
            before, phase="before", expected_scope=expected, allow_legacy_archive=True)
        after_data, after_start, after_end = _packet(
            after, phase="after", expected_scope=expected, allow_legacy_archive=True)
        boundary = _time(dispatch["recorded_at"]) if dispatch is not None else _time(receipt["recorded_at"])
        receipt_at = _time(receipt["recorded_at"])
        if not (before_start <= before_end <= boundary <= receipt_at <= after_start <= after_end):
            raise ValueError()
    except PilotBindingError:
        raise
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, RecursionError):
        raise PilotBindingError("collection-binding-invalid") from None
    return archive.store_after(
        journal=journal, handle=handle, approved_plan=approved_plan,
        pricelabs_before=before_data["pricelabs_state"],
        nowistay_before=before_data["nowistay_state"],
        pricelabs_after=after_data["pricelabs_state"],
        nowistay_after=after_data["nowistay_state"],
        override_before=before_data["override_state"],
        override_after=after_data["override_state"],
        source_snapshots={
            "pricelabs-before": before_data["source_snapshots"]["pricelabs"],
            "nowistay-before": before_data["source_snapshots"]["nowistay"],
            "pricelabs-after": after_data["source_snapshots"]["pricelabs"],
            "nowistay-after": after_data["source_snapshots"]["nowistay"],
        },
        collection_records={
            "before": _collection_record(before_data, before.record_hash),
            "after": _collection_record(after_data, after.record_hash),
        },
        nowistay_sources={
            phase: (
                "nowistay-readonly"
                if data["schema_version"] == LEGACY_COLLECTION_SCHEMA
                else "nowistay-public-rest"
            )
            for phase, data in (("before", before_data), ("after", after_data))
        },
    )

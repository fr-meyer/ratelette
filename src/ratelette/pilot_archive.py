"""Retain immutable private pilot evidence; no transport or execution authority."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_collection import (
    LEGACY_SCHEMA as LEGACY_COLLECTION_SCHEMA,
    PL_ORIGIN,
    SCHEMA as COLLECTION_SCHEMA,
    _assert_nowistay_receipts,
    quote_path_part,
)
from ratelette.pilot_journal import (
    PilotExecutionHandle, PilotExecutionJournal, PilotJournalError,
    _canonical, _check_handle, _MAX_RECORD_BYTES,
)
from ratelette.pilot_recovery import build_pilot_recovery_assessment
from ratelette.pilot_verification import build_pilot_readback_report

LEGACY_ARCHIVE_SCHEMA = "ratelette.pilot_evidence_archive/v1"
SCHEMA = "ratelette.pilot_evidence_archive/v2"
MAX_ARCHIVE_RECORDS = 256
_SOURCE_NAMES = {"pricelabs-before", "nowistay-before", "pricelabs-after", "nowistay-after"}
_SEALED_PHASES = {"accepted-unverified", "rejected", "unknown", "not-sent"}
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_SECRET_KEYS = {"auth", "authentication", "bearer", "jwt", "pwd"}
# Conventional credential names, including provider/header prefixes. Match
# suffixes rather than substrings so token_count/secret_version stay metadata.
_SECRET_SUFFIXES = ("authorization", "authorizationheader", "credential", "credentials",
                    "token", "secret", "password", "passwd", "passwordhash",
                    "privatekey", "apikey", "accesskey", "apikeyid", "accesskeyid",
                    "sessionkey", "secretkey", "signingkey", "jwtkey",
                    "cookie", "cookies", "setcookie", "cookieheader")
_AUTHORITY = ("writes_enabled", "provider_writes_enabled", "rollback_authorized",
              "automatic_rollback_allowed", "automatic_retry_allowed",
              "live_pilot_complete", "automation_ready", "source_authentication_proven")

_COLLECTION_META = {"schema_version", "mode", "phase", "scope",
                    "collection_started_at", "collection_completed_at",
                    "provenance", "snapshot_hashes", "record_hash"}
_COLLECTION_HASHES = {"pricelabs", "nowistay", "pricelabs_state",
                      "nowistay_state", "override_state"}
_COLLECTION_FALSE = ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "live_pilot_complete",
                     "automatic_retry_allowed", "rollback_authorized",
                     "automation_ready")
_LEGACY_BRIDGE_NAME = "m" + "cp"
_LEGACY_NOWISTAY_ENDPOINT = f"https://api.nowistay.com/{_LEGACY_BRIDGE_NAME}"
_LEGACY_NOWISTAY_SERVER = "ratelette-nowistay-readonly"


def _nowistay_sources(collection_records: dict[str, Any] | None) -> dict[str, str] | None:
    if collection_records is None:
        return None
    return {
        phase: (
            "nowistay-readonly"
            if collection_records[phase]["schema_version"] == LEGACY_COLLECTION_SCHEMA
            else "nowistay-public-rest"
        )
        for phase in ("before", "after")
    }


def _assert_nowistay_source_contract(value: Any) -> None:
    if (
        not isinstance(value, dict)
        or set(value) != {"before", "after"}
        or any(
            source not in {"nowistay-public-rest", "nowistay-readonly"}
            for source in value.values()
        )
    ):
        raise ValueError()


def _collection_digest(value: Any) -> str:
    # The collector uses ensure_ascii=False; the journal/archive JSON does not.
    data = json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _collection_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError()
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError()
    return stamp


def _assert_collection_receipts(
    meta: dict[str, Any], *, expected_scope: dict[str, str], stay_date: str,
    started: datetime, completed: datetime,
    pricelabs_source: dict[str, Any] | None = None,
) -> None:
    """Validate retained routes, scope, status and clocks for both providers.

    When raw PriceLabs bodies are still available, also bind each response
    digest to its retained body. Redacted archives intentionally omit only
    that raw-body comparison.
    """
    provenance = meta["provenance"]
    if (
        not isinstance(provenance, dict)
        or set(provenance) != {"pricelabs", "nowistay"}
        or not isinstance(provenance["pricelabs"], list)
        or len(provenance["pricelabs"]) != 3
    ):
        raise ValueError()
    ns = provenance["nowistay"]
    if meta["schema_version"] == COLLECTION_SCHEMA:
        ns_completed = _assert_nowistay_receipts(
            ns,
            property_id=expected_scope["property_id"],
            stay_date=stay_date,
            started=started,
            completed=completed,
        )
    else:
        expected_params = {
            "property_id": int(expected_scope["property_id"]),
            "start_date": stay_date,
            "end_date": stay_date,
        }
        expected_ns = {
            "provider": "nowistay",
            "endpoint": _LEGACY_NOWISTAY_ENDPOINT,
            "server": _LEGACY_NOWISTAY_SERVER,
            "tool": "get_calendar_ari",
            "params": expected_params,
            "mode": "read-only",
            "writes_enabled": False,
            "origin_policy": f"pinned-{_LEGACY_BRIDGE_NAME}-configuration",
        }
        if (
            not isinstance(ns, dict)
            or set(ns) != set(expected_ns) | {"started_at", "completed_at"}
            or any(ns[key] != value for key, value in expected_ns.items())
            or type(ns["params"]["property_id"]) is not int
        ):
            raise ValueError()
        ns_started = _collection_time(ns["started_at"])
        ns_completed = _collection_time(ns["completed_at"])
        if not started <= ns_started <= ns_completed <= completed:
            raise ValueError()

    listing_path = "/listings/" + quote_path_part(expected_scope["listing_id"])
    expected_pl = (
        {"endpoint": PL_ORIGIN + listing_path, "method": "GET",
         "query": None, "body": None},
        {"endpoint": PL_ORIGIN + "/listing_prices", "method": "POST",
         "query": None,
         "body": {"listings": [{"pms": expected_scope["pms"],
                                  "id": expected_scope["listing_id"]}]}},
        {"endpoint": PL_ORIGIN + listing_path + "/overrides?"
                     + urlencode({"pms": expected_scope["pms"]}), "method": "GET",
         "query": {"pms": expected_scope["pms"]}, "body": None},
    )
    previous = ns_completed
    for receipt, field, route in zip(
        provenance["pricelabs"],
        ("listing_detail", "listing_prices", "overrides"), expected_pl,
    ):
        expected_receipt = {
            "provider": "pricelabs", "origin_policy": "verified-https-no-redirect",
            "http_status": 200, **route,
        }
        if (
            not isinstance(receipt, dict)
            or set(receipt) != set(expected_receipt) | {
                "started_at", "completed_at", "response_hash"}
            or any(receipt[key] != value for key, value in expected_receipt.items())
            or not isinstance(receipt["response_hash"], str)
            or not _HASH.fullmatch(receipt["response_hash"])
            or (
                pricelabs_source is not None
                and receipt["response_hash"]
                != _collection_digest(pricelabs_source[field])
            )
        ):
            raise ValueError()
        receipt_start = _collection_time(receipt["started_at"])
        receipt_end = _collection_time(receipt["completed_at"])
        if not previous <= receipt_start <= receipt_end <= completed:
            raise ValueError()
        previous = receipt_end


def _assert_collection_binding(
    metadata: Any, normalized: dict[str, Any], sources: dict[str, Any],
    approved_plan: dict[str, Any], saved: dict[str, Any],
) -> None:
    """Rebuild each collector packet from stored data and verify its exact hash."""
    if not isinstance(metadata, dict) or set(metadata) != {"before", "after"}:
        raise ValueError()
    intent = saved["intent"]
    intent_scope = intent["scope"]
    dates = intent_scope["exact_dates"]
    verification_scope = approved_plan["pilot_verification_scope"]
    if (not isinstance(dates, list) or len(dates) != 1
        or verification_scope["price_basis"] != "nightly"):
        raise ValueError()
    expected_scope = {
        "listing_id": intent_scope["listing_id"], "pms": intent_scope["pms"],
        "property_id": verification_scope["property_id"],
        "currency": intent["request"]["body"]["overrides"][0]["currency"],
        "stay_date": dates[0],
    }
    times = {}
    for phase in ("before", "after"):
        meta = metadata[phase]
        if (not isinstance(meta, dict)
            or set(meta) not in (
                _COLLECTION_META,
                _COLLECTION_META | set(_COLLECTION_FALSE),
            )
            or meta["schema_version"] not in {
                LEGACY_COLLECTION_SCHEMA, COLLECTION_SCHEMA,
            }
            or meta["mode"] != "read-only" or meta["phase"] != phase
            or meta["scope"] != expected_scope
            or not isinstance(meta["record_hash"], str)
            or not _HASH.fullmatch(meta["record_hash"])
            or not isinstance(meta["snapshot_hashes"], dict)
            or set(meta["snapshot_hashes"]) != _COLLECTION_HASHES):
            raise ValueError()
        if any(meta.get(key, False) is not False for key in _COLLECTION_FALSE):
            raise ValueError()
        started = _collection_time(meta["collection_started_at"])
        completed = _collection_time(meta["collection_completed_at"])
        if started > completed:
            raise ValueError()
        source = {"pricelabs": sources["pricelabs-" + phase],
                  "nowistay": sources["nowistay-" + phase]}
        # The saved source hash binds the retained provider snapshot without
        # retaining credentials, tokens, authorization headers, or raw bytes.
        if meta["snapshot_hashes"]["nowistay"] != _collection_digest(source["nowistay"]):
            raise ValueError()
        states = {"pricelabs_state": normalized["pricelabs_" + phase],
                  "nowistay_state": normalized["nowistay_" + phase],
                  "override_state": normalized["override_" + phase]}
        _assert_collection_receipts(
            meta,
            expected_scope=expected_scope,
            stay_date=dates[0],
            started=started,
            completed=completed,
            pricelabs_source=source["pricelabs"],
        )
        for state in states.values():
            observed = _collection_time(state["observed_at"])
            if not started <= observed <= completed:
                raise ValueError()
        expected_hashes = {key: _collection_digest(value)
                           for key, value in {**source, **states}.items()}
        if meta["snapshot_hashes"] != expected_hashes:
            raise ValueError()
        rebuilt = {key: meta[key] for key in _COLLECTION_META - {"record_hash"}}
        rebuilt.update(states, source_snapshots=source)
        rebuilt.update({key: False for key in _COLLECTION_FALSE})
        if _collection_digest(rebuilt) != meta["record_hash"]:
            raise ValueError()
        times[phase] = (started, completed)
    dispatch, receipt = saved["dispatch"], saved["receipt"]
    boundary = _collection_time(dispatch["recorded_at"]) if dispatch else _collection_time(receipt["recorded_at"])
    receipt_at = _collection_time(receipt["recorded_at"])
    if not (times["before"][1] <= boundary <= receipt_at <= times["after"][0]):
        raise ValueError()


def _assert_redacted_collection_binding(
    metadata: Any,
    normalized: dict[str, Any],
    source_hashes: dict[str, str],
    nowistay_sources: dict[str, str],
    approved_plan: dict[str, Any],
    saved: dict[str, Any],
) -> None:
    """Validate a durable collector binding without retained provider bodies.

    Full raw-body and receipt binding is checked before storage by
    ``_assert_collection_binding``. The durable record keeps only source
    digests, normalized states, provenance metadata, and collection hashes.
    """
    if (
        not isinstance(metadata, dict)
        or set(metadata) != {"before", "after"}
        or not isinstance(source_hashes, dict)
        or set(source_hashes) != _SOURCE_NAMES
        or any(
            not isinstance(value, str) or not _HASH.fullmatch(value)
            for value in source_hashes.values()
        )
    ):
        raise ValueError()
    _assert_nowistay_source_contract(nowistay_sources)
    if _nowistay_sources(metadata) != nowistay_sources:
        raise ValueError()

    intent = saved["intent"]
    intent_scope = intent["scope"]
    dates = intent_scope["exact_dates"]
    verification_scope = approved_plan["pilot_verification_scope"]
    if (
        not isinstance(dates, list)
        or len(dates) != 1
        or verification_scope["price_basis"] != "nightly"
    ):
        raise ValueError()
    expected_scope = {
        "listing_id": intent_scope["listing_id"],
        "pms": intent_scope["pms"],
        "property_id": verification_scope["property_id"],
        "currency": intent["request"]["body"]["overrides"][0]["currency"],
        "stay_date": dates[0],
    }
    times = {}
    for phase in ("before", "after"):
        meta = metadata[phase]
        if (
            not isinstance(meta, dict)
            or set(meta) != _COLLECTION_META | set(_COLLECTION_FALSE)
            or meta["schema_version"]
            not in {LEGACY_COLLECTION_SCHEMA, COLLECTION_SCHEMA}
            or meta["mode"] != "read-only"
            or meta["phase"] != phase
            or meta["scope"] != expected_scope
            or not isinstance(meta["record_hash"], str)
            or not _HASH.fullmatch(meta["record_hash"])
            or not isinstance(meta["snapshot_hashes"], dict)
            or set(meta["snapshot_hashes"]) != _COLLECTION_HASHES
            or any(meta[key] is not False for key in _COLLECTION_FALSE)
        ):
            raise ValueError()
        started = _collection_time(meta["collection_started_at"])
        completed = _collection_time(meta["collection_completed_at"])
        if started > completed:
            raise ValueError()
        _assert_collection_receipts(
            meta,
            expected_scope=expected_scope,
            stay_date=dates[0],
            started=started,
            completed=completed,
        )
        if (
            source_hashes["pricelabs-" + phase]
            != meta["snapshot_hashes"]["pricelabs"]
            or source_hashes["nowistay-" + phase]
            != meta["snapshot_hashes"]["nowistay"]
        ):
            raise ValueError()
        states = {
            "pricelabs_state": normalized["pricelabs_" + phase],
            "nowistay_state": normalized["nowistay_" + phase],
            "override_state": normalized["override_" + phase],
        }
        if any(
            _collection_digest(state) != meta["snapshot_hashes"][key]
            for key, state in states.items()
        ):
            raise ValueError()
        for state in states.values():
            observed = _collection_time(state["observed_at"])
            if not started <= observed <= completed:
                raise ValueError()
        times[phase] = (started, completed)
    dispatch, receipt = saved["dispatch"], saved["receipt"]
    boundary = (
        _collection_time(dispatch["recorded_at"])
        if dispatch
        else _collection_time(receipt["recorded_at"])
    )
    receipt_at = _collection_time(receipt["recorded_at"])
    if not (times["before"][1] <= boundary <= receipt_at <= times["after"][0]):
        raise ValueError()


def _explicit_collection_authority(
    metadata: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Make accepted legacy authority omissions explicit for v2 storage.

    ``_assert_collection_binding`` runs first, so any supplied authority value
    has already been proved to be exactly false. This compatibility bridge only
    materializes absent false values; it never replaces or erases authority.
    """
    return {
        phase: {
            **metadata[phase],
            **{
                key: False
                for key in _COLLECTION_FALSE
                if key not in metadata[phase]
            },
        }
        for phase in ("before", "after")
    }


class PilotArchiveError(ValueError):
    """Safe category only; no private provider text or paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotDownstreamAttemptState:
    execution_id: str
    status: str
    immediate_archive_hash: str
    marker_hash: str | None = None
    manual_review_required: bool = True
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


@dataclass(frozen=True)
class PilotEvidenceHandle:
    execution_id: str
    plan_hash: str
    intent_hash: str
    record_hash: str


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _freeze(value: Any) -> Any:
    """Bound JSON and refuse credential-bearing keys before persistence."""
    def check(item, depth=0):
        if depth > 48:
            raise ValueError()
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ValueError()
                folded = "".join(char for char in key.casefold() if char.isalnum())
                if folded in _SECRET_KEYS or folded.endswith(_SECRET_SUFFIXES):
                    raise ValueError()
                check(child, depth + 1)
        elif isinstance(item, (list, tuple)):
            for child in item:
                check(child, depth + 1)
    try:
        check(value)
        data = _canonical(value)
        if len(data) > _MAX_RECORD_BYTES:
            raise ValueError()
        return json.loads(data)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise PilotArchiveError("invalid-evidence") from None


def _check_evidence_handle(handle):
    if type(handle) is not PilotEvidenceHandle:
        raise PilotArchiveError("invalid-handle")
    try:
        _check_handle(PilotExecutionHandle(handle.execution_id, handle.plan_hash, handle.intent_hash))
        if not isinstance(handle.record_hash, str) or not _HASH.fullmatch(handle.record_hash):
            raise ValueError()
    except (PilotJournalError, ValueError):
        raise PilotArchiveError("invalid-handle") from None


class PilotEvidenceArchive:
    """One private Linux root, one sealed after-evidence packet per execution/plan.

    Reuse the reviewed journal storage boundary: descriptor-anchored trusted
    parents/root, private regular single-link files, exclusive writes, flock
    and file/directory fsync. The archive root must be separate from any journal.
    Hashes bind supplied evidence; they do not authenticate its provider origin.
    """

    def __init__(self, root: str | Path, *, native_effects=None):
        try:
            self._storage = PilotExecutionJournal(root, native_effects=native_effects)
        except PilotJournalError as exc:
            raise PilotArchiveError(exc.code) from None
        self.root = self._storage.root

    @staticmethod
    def _journal(journal, handle):
        if type(journal) is not PilotExecutionJournal or type(handle) is not PilotExecutionHandle:
            raise PilotArchiveError("journal-invalid")
        try:
            saved = journal.inspect(handle)
        except (PilotJournalError, RecursionError) as exc:
            code = "journal-busy" if getattr(exc, "code", None) == "journal-busy" else "journal-unresolved"
            raise PilotArchiveError(code) from None
        if saved["phase"] not in _SEALED_PHASES or saved["receipt"] is None:
            raise PilotArchiveError("journal-receipt-unsealed")
        return saved

    def _separate_root(self, journal):
        if self._storage._root_identity == journal._root_identity:
            raise PilotArchiveError("archive-root-is-journal")

    def _read_record(self, root_fd, name):
        try:
            envelope = self._storage._read(root_fd, name)
            if set(envelope) != {"record", "record_hash"}:
                raise ValueError()
            record, digest = envelope["record"], envelope["record_hash"]
            common = {
                "schema_version", "mode", "recorded_at", "execution_id",
                "plan_hash", "intent_hash", "journal_records",
                "journal_records_hash", "journal_storage_identity",
                "archive_storage_identity", "approved_plan",
                "normalized_snapshots", "snapshot_hashes", "verification",
                "recovery", *_AUTHORITY,
            }
            if not isinstance(record, dict):
                raise ValueError()
            schema = record.get("schema_version")
            if schema == LEGACY_ARCHIVE_SCHEMA:
                required = common | {"source_snapshots"}
                if set(record) not in (required, required | {"collection_records"}):
                    raise ValueError()
                if record.get("collection_records") is not None:
                    _assert_collection_binding(
                        record["collection_records"],
                        record["normalized_snapshots"],
                        record["source_snapshots"],
                        record["approved_plan"],
                        record["journal_records"],
                    )
            elif schema == SCHEMA:
                required = common | {"collection_records", "nowistay_sources"}
                if set(record) != required or "source_snapshots" in record:
                    raise ValueError()
                _assert_nowistay_source_contract(record["nowistay_sources"])
                normalized = record["normalized_snapshots"]
                hashes = record["snapshot_hashes"]
                if (
                    not isinstance(normalized, dict)
                    or not isinstance(hashes, dict)
                    or set(hashes)
                    != set(normalized) | {"source:" + name for name in _SOURCE_NAMES}
                    or any(hashes[key] != _digest(value)
                           for key, value in normalized.items())
                ):
                    raise ValueError()
                source_hashes = {
                    name: hashes["source:" + name] for name in _SOURCE_NAMES
                }
                if record["collection_records"] is not None:
                    _assert_redacted_collection_binding(
                        record["collection_records"],
                        normalized,
                        source_hashes,
                        record["nowistay_sources"],
                        record["approved_plan"],
                        record["journal_records"],
                    )
            else:
                raise ValueError()
            stamp = datetime.fromisoformat(record["recorded_at"])
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError()
            if (not isinstance(record["journal_records"], dict)
                or record["journal_records_hash"] != _digest(record["journal_records"])
                or not isinstance(record["journal_storage_identity"], list)
                or len(record["journal_storage_identity"]) != 2
                or any(type(value) is not int or value < 0 for value in record["journal_storage_identity"])):
                raise ValueError()
            for report in (record["verification"], record["recovery"]):
                if (not isinstance(report, dict) or report.get("mode") != "evidence-only"
                    or any(report[key] is not False for key in (*_AUTHORITY, "changed_price_propagation_proven") if key in report)):
                    raise ValueError()
            identity = PilotEvidenceHandle(record["execution_id"], record["plan_hash"],
                                           record["intent_hash"], digest)
            _check_evidence_handle(identity)
            if name != "archive_" + identity.execution_id + ".json" or digest != _digest(record):
                raise ValueError()
            if any(record.get(key) is not False for key in _AUTHORITY):
                raise ValueError()
            if (record.get("mode") != "evidence-only"
                or record.get("archive_storage_identity") != list(self._storage._root_identity)):
                raise ValueError()
            return record, identity
        except (KeyError, TypeError, ValueError, RecursionError):
            raise PilotArchiveError("archive-integrity-invalid") from None

    def store_after(
        self, *, journal: PilotExecutionJournal, handle: PilotExecutionHandle,
        approved_plan: dict[str, Any], pricelabs_before: dict[str, Any],
        nowistay_before: dict[str, Any], pricelabs_after: dict[str, Any],
        nowistay_after: dict[str, Any], override_before: dict[str, Any],
        override_after: dict[str, Any], source_snapshots: dict[str, Any],
        nowistay_sources: dict[str, str],
        collection_records: dict[str, Any] | None = None,
    ) -> PilotEvidenceHandle:
        """Freeze inputs and recompute reports; retain blocked evidence too.

        A saved packet confers no live-write, retry, recovery, authenticity or
        completion authority. Never free a filename after failed write/fsync.
        """
        saved = self._journal(journal, handle)
        self._separate_root(journal)
        inputs = _freeze({
            "approved_plan": approved_plan, "pricelabs_before": pricelabs_before,
            "nowistay_before": nowistay_before, "pricelabs_after": pricelabs_after,
            "nowistay_after": nowistay_after, "override_before": override_before,
            "override_after": override_after, "source_snapshots": source_snapshots,
            "nowistay_sources": nowistay_sources,
            "collection_records": collection_records,
        })
        if (not isinstance(inputs["approved_plan"], dict)
            or plan_hash(inputs["approved_plan"]) != handle.plan_hash):
            raise PilotArchiveError("approved-plan-mismatch")
        collection_records = inputs.pop("collection_records")
        raw = inputs.pop("source_snapshots")
        declared_nowistay_sources = inputs.pop("nowistay_sources")
        if (not isinstance(raw, dict) or set(raw) != _SOURCE_NAMES
            or any(not isinstance(value, (dict, list)) or not value for value in raw.values())):
            raise PilotArchiveError("source-snapshots-incomplete")
        try:
            _assert_nowistay_source_contract(declared_nowistay_sources)
        except ValueError:
            raise PilotArchiveError("nowistay-source-contract-invalid") from None
        normalized = {key: value for key, value in inputs.items() if key != "approved_plan"}
        if collection_records is not None:
            try:
                _assert_collection_binding(collection_records, normalized, raw,
                                           inputs["approved_plan"], saved)
                if _nowistay_sources(collection_records) != declared_nowistay_sources:
                    raise ValueError()
            except (KeyError, TypeError, ValueError, IndexError, OverflowError, RecursionError):
                raise PilotArchiveError("collection-binding-invalid") from None
            # Archive v2 requires every retained authority assertion to be
            # explicit. Older callers could omit the flags after the complete
            # source packet (including false flags) had already been rebound to
            # record_hash above. Preserve that compatibility without weakening
            # the durable v2 reader or manufacturing positive authority.
            collection_records = _explicit_collection_authority(collection_records)
        expected_nowistay_sources = declared_nowistay_sources
        verification_inputs = {key: value for key, value in inputs.items() if key != "override_before"}
        verification = build_pilot_readback_report(
            journal=journal, handle=handle,
            nowistay_sources=expected_nowistay_sources,
            **verification_inputs,
        )
        recovery = build_pilot_recovery_assessment(
            journal=journal, handle=handle,
            nowistay_sources=expected_nowistay_sources,
            **inputs,
        )
        # Reports are derived here; caller-supplied certification is never accepted.
        record = _freeze({
            "schema_version": SCHEMA, "mode": "evidence-only",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "execution_id": handle.execution_id, "plan_hash": handle.plan_hash,
            "intent_hash": handle.intent_hash, "journal_records": saved,
            "journal_storage_identity": list(journal._root_identity),
            "archive_storage_identity": list(self._storage._root_identity),
            "journal_records_hash": _digest(saved),
            "approved_plan": inputs["approved_plan"],
            "normalized_snapshots": normalized,
            "nowistay_sources": declared_nowistay_sources,
            "collection_records": collection_records,
            "snapshot_hashes": {
                **{key: _digest(value) for key, value in normalized.items()},
                **{"source:" + key: _digest(value) for key, value in raw.items()},
            },
            "verification": verification, "recovery": recovery,
            **{key: False for key in _AUTHORITY},
        })
        evidence_handle = PilotEvidenceHandle(handle.execution_id, handle.plan_hash,
                                             handle.intent_hash, _digest(record))
        envelope = {"record": record, "record_hash": evidence_handle.record_hash}
        if len(_canonical(envelope)) > _MAX_RECORD_BYTES:
            raise PilotArchiveError("invalid-evidence")
        try:
            with self._storage._locked() as root_fd:
                try:
                    names = [name for name in os.listdir(root_fd)
                             if name.startswith("archive_") and name.endswith(".json")]
                except OSError:
                    raise PilotArchiveError("storage-error") from None
                if len(names) >= MAX_ARCHIVE_RECORDS:
                    raise PilotArchiveError("archive-capacity-reached")
                for name in names:
                    _, prior = self._read_record(root_fd, name)
                    if prior.execution_id == handle.execution_id or prior.plan_hash == handle.plan_hash:
                        raise PilotArchiveError("archive-already-consumed")
                # Keep the final comparison and durable archive commit in one
                # journal transaction. Lock order is archive then journal;
                # nonblocking locks fail closed instead of waiting/retrying.
                with journal._locked() as journal_fd:
                    current = journal._records(journal_fd, handle)
                    expected = (saved["intent"], saved["dispatch"], saved["receipt"])
                    if current != expected:
                        raise PilotArchiveError("journal-binding-mismatch")
                    self._storage._write_new(
                        root_fd, "archive_" + handle.execution_id + ".json", envelope)
        except PilotJournalError as exc:
            raise PilotArchiveError(exc.code) from None
        return evidence_handle

    def inspect(self, *, journal: PilotExecutionJournal, handle: PilotEvidenceHandle) -> dict[str, Any]:
        """Verify sealed packet integrity and current immutable journal binding."""
        _check_evidence_handle(handle)
        execution = PilotExecutionHandle(handle.execution_id, handle.plan_hash, handle.intent_hash)
        saved = self._journal(journal, execution)
        self._separate_root(journal)
        try:
            with self._storage._locked() as root_fd:
                record, observed = self._read_record(root_fd, "archive_" + handle.execution_id + ".json")
                if (observed != handle or record["journal_records"] != saved
                    or record["journal_records_hash"] != _digest(saved)
                    or record["journal_storage_identity"] != list(journal._root_identity)):
                    raise PilotArchiveError("journal-binding-mismatch")
                return record
        except PilotJournalError as exc:
            raise PilotArchiveError(exc.code) from None

    def reserve_after_collection_attempt(
        self, *, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    ) -> None:
        """Durably consume one after-read attempt before any provider observation.

        A marker remains after collection, archive failure, or process crash.
        Only a complete archive may be rediscovered for read-only use; a
        marker without one requires manual review and blocks another read.
        """
        saved = self._journal(journal, execution)
        self._separate_root(journal)
        marker = {
            "schema_version": SCHEMA, "kind": "after-collection-attempt",
            "execution_id": execution.execution_id,
            "plan_hash": execution.plan_hash, "intent_hash": execution.intent_hash,
            "journal_records_hash": _digest(saved),
            "journal_storage_identity": list(journal._root_identity),
            "archive_storage_identity": list(self._storage._root_identity),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            with self._storage._locked() as root_fd:
                archive_name = "archive_" + execution.execution_id + ".json"
                attempt_name = "after_attempt_" + execution.execution_id + ".json"
                if self._storage._read(root_fd, archive_name, optional=True) is not None:
                    raise PilotArchiveError("archive-already-consumed")
                if self._storage._read(root_fd, attempt_name, optional=True) is not None:
                    raise PilotArchiveError("after-attempt-unresolved")
                # Use the same archive->journal lock order as store_after.
                with journal._locked() as journal_fd:
                    current = journal._records(journal_fd, execution)
                    if current != (saved["intent"], saved["dispatch"], saved["receipt"]):
                        raise PilotArchiveError("journal-binding-mismatch")
                    self._storage._write_new(root_fd, attempt_name, marker)
        except PilotJournalError as exc:
            raise PilotArchiveError(exc.code) from None

    def read_after_attempt_state(
        self, *, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    ) -> tuple[PilotEvidenceHandle | None, bool]:
        """Read sealed archive and attempt marker together without write authority."""
        saved = self._journal(journal, execution)
        self._separate_root(journal)
        try:
            with self._storage._locked() as root_fd:
                marker = self._storage._read(
                    root_fd, "after_attempt_" + execution.execution_id + ".json",
                    optional=True)
                if marker is not None:
                    expected = {
                        "schema_version": SCHEMA, "kind": "after-collection-attempt",
                        "execution_id": execution.execution_id,
                        "plan_hash": execution.plan_hash,
                        "intent_hash": execution.intent_hash,
                        "journal_records_hash": _digest(saved),
                        "journal_storage_identity": list(journal._root_identity),
                        "archive_storage_identity": list(self._storage._root_identity),
                    }
                    try:
                        stamp = datetime.fromisoformat(marker["recorded_at"])
                        if (set(marker) != set(expected) | {"recorded_at"}
                            or _canonical(marker) != _canonical(
                                {**expected, "recorded_at": marker["recorded_at"]})
                            or stamp.tzinfo is None or stamp.utcoffset() is None):
                            raise ValueError()
                    except (KeyError, TypeError, ValueError, OverflowError):
                        raise PilotArchiveError("after-attempt-invalid") from None
                archive_name = "archive_" + execution.execution_id + ".json"
                evidence = None
                if self._storage._read(root_fd, archive_name, optional=True) is not None:
                    record, evidence = self._read_record(root_fd, archive_name)
                    if (evidence.execution_id != execution.execution_id
                        or evidence.plan_hash != execution.plan_hash
                        or evidence.intent_hash != execution.intent_hash
                        or record["journal_records"] != saved
                        or record["journal_storage_identity"] != list(journal._root_identity)
                        or record.get("collection_records") is None):
                        raise PilotArchiveError("journal-binding-mismatch")
                    # This archive can only arise from the after collector, which
                    # commits the attempt marker before observing providers.
                    if (marker is None
                        or stamp > datetime.fromisoformat(record["recorded_at"])):
                        raise PilotArchiveError("after-attempt-invalid")
                with journal._locked() as journal_fd:
                    current = journal._records(journal_fd, execution)
                    if current != (saved["intent"], saved["dispatch"], saved["receipt"]):
                        raise PilotArchiveError("journal-binding-mismatch")
                return evidence, marker is not None
        except PilotJournalError as exc:
            raise PilotArchiveError(exc.code) from None

    def _downstream_source(
        self, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    ) -> tuple[dict[str, Any], PilotEvidenceHandle, datetime]:
        """Resolve one accepted, sealed immediate archive before a later read."""
        try:
            saved = self._journal(journal, execution)
            self._separate_root(journal)
            if saved["phase"] != "accepted-unverified":
                raise ValueError()
            evidence, attempted = self.read_after_attempt_state(
                journal=journal, execution=execution)
            if evidence is None or attempted is not True:
                raise ValueError()
            record = self.inspect(journal=journal, handle=evidence)
            completed = _collection_time(
                record["collection_records"]["after"]["collection_completed_at"])
            return saved, evidence, completed
        except Exception:
            raise PilotArchiveError("downstream-source-unresolved") from None

    def reserve_downstream_collection_attempt(
        self, *, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    ) -> PilotDownstreamAttemptState:
        """Consume one later two-packet read attempt before either provider call.

        A partial marker or interrupted read remains consumed. This method
        performs no provider operation and grants no retry or write authority.
        """
        saved, immediate, completed = self._downstream_source(journal, execution)
        recorded = datetime.now(timezone.utc)
        if recorded < completed:
            raise PilotArchiveError("downstream-source-unresolved")
        marker = {
            "schema_version": SCHEMA, "kind": "downstream-collection-attempt",
            "execution_id": execution.execution_id,
            "plan_hash": execution.plan_hash,
            "intent_hash": execution.intent_hash,
            "journal_records_hash": _digest(saved),
            "journal_storage_identity": list(journal._root_identity),
            "archive_storage_identity": list(self._storage._root_identity),
            "immediate_archive_hash": immediate.record_hash,
            "immediate_after_completed_at": completed.isoformat(),
            "recorded_at": recorded.isoformat(),
        }
        name = "downstream_attempt_" + execution.execution_id + ".json"
        try:
            with self._storage._locked() as root_fd:
                if self._storage._read(root_fd, name, optional=True) is not None:
                    raise PilotArchiveError("downstream-attempt-consumed")
                if self._storage._read(
                    root_fd, "downstream_pair_" + execution.execution_id + ".json",
                    optional=True) is not None:
                    raise PilotArchiveError("downstream-source-unresolved")
                _, current_archive = self._read_record(
                    root_fd, "archive_" + execution.execution_id + ".json")
                if (current_archive != immediate
                    or self._storage._read(
                        root_fd, "after_attempt_" + execution.execution_id + ".json",
                        optional=True) is None):
                    raise PilotArchiveError("downstream-source-unresolved")
                with journal._locked() as journal_fd:
                    current = journal._records(journal_fd, execution)
                    if current != (saved["intent"], saved["dispatch"], saved["receipt"]):
                        raise PilotArchiveError("downstream-source-unresolved")
                    self._storage._write_new(root_fd, name, marker)
        except PilotArchiveError:
            raise
        except PilotJournalError:
            raise PilotArchiveError("downstream-attempt-unresolved") from None
        return PilotDownstreamAttemptState(
            execution.execution_id, "attempt-recorded",
            immediate.record_hash, _digest(marker))

    def read_downstream_attempt_state(
        self, *, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    ) -> PilotDownstreamAttemptState:
        """Classify a later read marker after restart without replay authority."""
        saved, immediate, completed = self._downstream_source(journal, execution)
        name = "downstream_attempt_" + execution.execution_id + ".json"
        try:
            with self._storage._locked() as root_fd:
                _, current_archive = self._read_record(
                    root_fd, "archive_" + execution.execution_id + ".json")
                if current_archive != immediate:
                    raise PilotArchiveError("downstream-source-unresolved")
                marker = self._storage._read(root_fd, name, optional=True)
                if marker is None:
                    return PilotDownstreamAttemptState(
                        execution.execution_id, "no-local-downstream-attempt",
                        immediate.record_hash)
                expected = {
                    "schema_version": SCHEMA, "kind": "downstream-collection-attempt",
                    "execution_id": execution.execution_id,
                    "plan_hash": execution.plan_hash,
                    "intent_hash": execution.intent_hash,
                    "journal_records_hash": _digest(saved),
                    "journal_storage_identity": list(journal._root_identity),
                    "archive_storage_identity": list(self._storage._root_identity),
                    "immediate_archive_hash": immediate.record_hash,
                    "immediate_after_completed_at": completed.isoformat(),
                }
                try:
                    stamp = _collection_time(marker["recorded_at"])
                    if (set(marker) != set(expected) | {"recorded_at"}
                        or _canonical(marker) != _canonical({
                            **expected, "recorded_at": marker["recorded_at"]})
                        or not completed <= stamp <= datetime.now(timezone.utc)):
                        raise ValueError()
                except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
                    raise PilotArchiveError("downstream-attempt-invalid") from None
                with journal._locked() as journal_fd:
                    current = journal._records(journal_fd, execution)
                    if current != (saved["intent"], saved["dispatch"], saved["receipt"]):
                        raise PilotArchiveError("downstream-source-unresolved")
                return PilotDownstreamAttemptState(
                    execution.execution_id, "attempt-recorded",
                    immediate.record_hash, _digest(marker))
        except PilotArchiveError:
            raise
        except PilotJournalError:
            raise PilotArchiveError("downstream-attempt-invalid") from None

    def find_sealed_handle(
        self, *, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    ) -> PilotEvidenceHandle | None:
        """Read back a sealed archive handle after a caller loses the return value.

        Absence means no complete archive record was found, not that the
        execution is safe to replay. An invalid or partial record blocks.
        """
        try:
            _check_handle(execution)
        except PilotJournalError:
            raise PilotArchiveError("journal-invalid") from None
        saved = self._journal(journal, execution)
        self._separate_root(journal)
        try:
            with self._storage._locked() as root_fd:
                name = "archive_" + execution.execution_id + ".json"
                if self._storage._read(root_fd, name, optional=True) is None:
                    return None
                record, observed = self._read_record(root_fd, name)
                if (observed.execution_id != execution.execution_id
                    or observed.plan_hash != execution.plan_hash
                    or observed.intent_hash != execution.intent_hash
                    or record["journal_records"] != saved
                    or record["journal_records_hash"] != _digest(saved)
                    or record["journal_storage_identity"] != list(journal._root_identity)):
                    raise PilotArchiveError("journal-binding-mismatch")
                return observed
        except PilotJournalError as exc:
            raise PilotArchiveError(exc.code) from None

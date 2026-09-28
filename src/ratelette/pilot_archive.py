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

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_journal import (
    PilotExecutionHandle, PilotExecutionJournal, PilotJournalError,
    _canonical, _check_handle, _MAX_RECORD_BYTES,
)
from ratelette.pilot_recovery import build_pilot_recovery_assessment
from ratelette.pilot_verification import build_pilot_readback_report

SCHEMA = "ratelette.pilot_evidence_archive/v1"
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


class PilotArchiveError(ValueError):
    """Safe category only; no private provider text or paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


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

    def __init__(self, root: str | Path):
        try:
            self._storage = PilotExecutionJournal(root)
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
            required = {"schema_version", "mode", "recorded_at", "execution_id", "plan_hash", "intent_hash",
                        "journal_records", "journal_records_hash", "journal_storage_identity",
                        "archive_storage_identity", "approved_plan", "normalized_snapshots",
                        "source_snapshots", "snapshot_hashes", "verification", "recovery"} | set(_AUTHORITY)
            if not isinstance(record, dict) or set(record) != required or record["schema_version"] != SCHEMA:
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
        })
        if (not isinstance(inputs["approved_plan"], dict)
            or plan_hash(inputs["approved_plan"]) != handle.plan_hash):
            raise PilotArchiveError("approved-plan-mismatch")
        raw = inputs.pop("source_snapshots")
        if (not isinstance(raw, dict) or set(raw) != _SOURCE_NAMES
            or any(not isinstance(value, (dict, list)) or not value for value in raw.values())):
            raise PilotArchiveError("source-snapshots-incomplete")
        normalized = {key: value for key, value in inputs.items() if key != "approved_plan"}
        verification_inputs = {key: value for key, value in inputs.items() if key != "override_before"}
        verification = build_pilot_readback_report(journal=journal, handle=handle, **verification_inputs)
        recovery = build_pilot_recovery_assessment(journal=journal, handle=handle, **inputs)
        # Reports are derived here; caller-supplied certification is never accepted.
        record = _freeze({
            "schema_version": SCHEMA, "mode": "evidence-only",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "execution_id": handle.execution_id, "plan_hash": handle.plan_hash,
            "intent_hash": handle.intent_hash, "journal_records": saved,
            "journal_storage_identity": list(journal._root_identity),
            "archive_storage_identity": list(self._storage._root_identity),
            "journal_records_hash": _digest(saved),
            "approved_plan": inputs["approved_plan"], "normalized_snapshots": normalized,
            "source_snapshots": raw,
            "snapshot_hashes": {**{key: _digest(value) for key, value in normalized.items()},
                                **{"source:" + key: _digest(value) for key, value in raw.items()}},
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

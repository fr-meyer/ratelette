"""Private execution evidence only; this module never invokes a provider."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ratelette.approval_ledger import ApprovalLedgerEntry, plan_hash
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
    PriceLabsLiveWriteGate,
    PriceLabsWriteDisabled,
    assert_batch_matches_approved_plan,
)

SCHEMA = "ratelette.pilot_execution_journal/v1"
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_MAX_RECORD_BYTES = 1_048_576


class PilotJournalError(ValueError):
    """Safe category only: no provider response or private path in the message."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotExecutionHandle:
    execution_id: str
    plan_hash: str
    intent_hash: str


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def _parse_datetime(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError()
    # Python 3.10's fromisoformat() does not accept the ISO 8601 UTC suffix.
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(text)


def _check_handle(handle: PilotExecutionHandle) -> None:
    if type(handle) is not PilotExecutionHandle or not all(
        isinstance(value, str) and regex.fullmatch(value)
        for value, regex in ((handle.execution_id, _SAFE_ID), (handle.plan_hash, _HASH), (handle.intent_hash, _HASH))
    ):
        raise PilotJournalError("invalid-handle")


def _intent(batch, gate, approved_plan, approval_entry) -> dict[str, Any]:
    try:
        if type(batch) is not PriceLabsClearFinalPriceKeepMinMaxBatch or len(batch.overrides) != 1:
            raise ValueError()
        item = batch.overrides[0]
        if type(item) is not PriceLabsClearFinalPriceKeepMinMaxOverride or batch.update_children is not False:
            raise ValueError()
        if item.min_price is None or item.max_price is None or not (
            item.min_price.is_finite() and item.max_price.is_finite() and 0 < item.min_price <= item.max_price
        ):
            raise ValueError()
        if not re.fullmatch(r"[A-Z]{3}", item.currency, flags=re.ASCII):
            raise ValueError()
        if type(gate) is not PriceLabsLiveWriteGate or gate.live_write_approved is not True:
            raise ValueError()
        if not isinstance(gate.execution_id, str) or not _SAFE_ID.fullmatch(gate.execution_id):
            raise ValueError()
        if not isinstance(gate.plan_hash, str) or not _HASH.fullmatch(gate.plan_hash):
            raise ValueError()
        if not all(isinstance(v, str) and v.strip() for v in (gate.plan_id, gate.approved_by, gate.after_snapshot_path)):
            raise ValueError()
        gate.assert_allows(batch)
        assert_batch_matches_approved_plan(batch, gate, approved_plan)
        if type(approval_entry) is not ApprovalLedgerEntry or approval_entry.decision != "approved":
            raise ValueError()
        if not _aware(gate.approved_at) or not _aware(approval_entry.decided_at):
            raise ValueError()
        if (approval_entry.plan_id != gate.plan_id or approval_entry.plan_hash != gate.plan_hash
            or approval_entry.approver != gate.approved_by or approval_entry.decided_at != gate.approved_at
            or not approval_entry.evidence_refs):
            raise ValueError()
        approval_hash = plan_hash(approval_entry.as_dict())
        if gate.approval_reference != "approval-ledger:" + gate.plan_hash:
            raise ValueError()
        request = {"method": "POST", "path": batch.path(), "body": batch.as_body()}
        scope = {
            "provider": "pricelabs", "listing_id": batch.listing_id, "pms": batch.pms,
            "exact_dates": batch.dates(), "max_dates": 1,
            "request_hash": _digest(request), "after_snapshot_path": gate.after_snapshot_path,
        }
        # The approved hash covers the PMS, exact wire payload, and evidence destination.
        if _canonical(approved_plan.get("pilot_scope")) != _canonical(scope):
            raise ValueError()
        intent = {
            "schema_version": SCHEMA, "kind": "intent", "execution_id": gate.execution_id,
            "plan_id": gate.plan_id, "plan_hash": gate.plan_hash, "approval_hash": approval_hash,
            "approved_by": gate.approved_by, "approved_at": gate.approved_at.isoformat(),
            "approval_reference": gate.approval_reference, "scope": scope, "request": request,
            "recorded_at": _now(), "provider_verification_required": True,
        }
        if len(_canonical(intent)) > _MAX_RECORD_BYTES:
            raise ValueError()
        return intent
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, PriceLabsWriteDisabled):
        raise PilotJournalError("invalid-intent") from None


class PilotExecutionJournal:
    """Single private Linux journal root; no authority to enable or send a write.

    Parents must already exist and be trusted. Reservations and uncertain sends
    are never removed or retried by this API. Each approved plan is single use.
    """

    def __init__(self, root: str | Path, *, native_effects=None):
        from ratelette.pilot_native_effects import NativePilotEffects
        if native_effects is not None and type(native_effects) is not NativePilotEffects:
            raise PilotJournalError("native-effect-context-blocked")
        self._native_effects = native_effects
        path = Path(root)
        if ".." in path.parts or not path.name:
            raise PilotJournalError("unsafe-root")
        self.root = path.absolute()
        parent_fd = root_fd = None
        try:
            parent_fd = self._open_parent()
            self._parent_identity = self._directory_identity(parent_fd)
            try:
                if native_effects is None:
                    os.mkdir(self.root.name, mode=0o700, dir_fd=parent_fd)
            except FileExistsError:
                pass
            root_fd = os.open(self.root.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            self._check_root(root_fd)
            self._root_identity = self._directory_identity(root_fd)
            os.fsync(root_fd)
            os.fsync(parent_fd)
        except OSError:
            raise PilotJournalError("unsafe-root") from None
        finally:
            if root_fd is not None:
                os.close(root_fd)
            if parent_fd is not None:
                os.close(parent_fd)
        with self._locked() as root_fd:
            os.fsync(root_fd)

    @staticmethod
    def _directory_identity(fd: int) -> tuple[int, int]:
        info = os.fstat(fd)
        return info.st_dev, info.st_ino

    @staticmethod
    def _check_root(fd: int) -> None:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PilotJournalError("unsafe-root")

    def _open_parent(self) -> int:
        """Traverse from / with openat/no-follow; return the validated anchor."""
        fd = None
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open("/", flags)
            parts = self.root.parent.parts[1:]
            for index in range(len(parts) + 1):
                info = os.fstat(fd)
                # A root-owned sticky ancestor such as /tmp protects each
                # owned child from other users' rename/unlink operations.
                # The journal's immediate parent must never be shared/writable.
                shared_ancestor = (index < len(parts) and info.st_uid == 0
                                   and bool(info.st_mode & stat.S_ISVTX))
                if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                    or (info.st_mode & 0o022 and not shared_ancestor)):
                    raise PilotJournalError("unsafe-parent")
                if index == len(parts):
                    result, fd = fd, None
                    return result
                child_fd = os.open(parts[index], flags, dir_fd=fd)
                os.close(fd)
                fd = child_fd
        except OSError:
            raise PilotJournalError("unsafe-parent") from None
        finally:
            if fd is not None:
                os.close(fd)
        raise PilotJournalError("unsafe-parent")

    @staticmethod
    def _check_file(fd: int) -> None:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise PilotJournalError("unsafe-record")

    @contextmanager
    def _locked(self) -> Iterator[int]:
        parent_fd = root_fd = lock_fd = None
        try:
            parent_fd = self._open_parent()
            if self._directory_identity(parent_fd) != self._parent_identity:
                raise PilotJournalError("unsafe-parent")
            root_fd = os.open(self.root.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            self._check_root(root_fd)
            if self._directory_identity(root_fd) != self._root_identity:
                raise PilotJournalError("unsafe-root")
            flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
            if self._native_effects is None:
                flags |= os.O_CREAT
            lock_fd = os.open(".lock", flags, 0o600, dir_fd=root_fd)
            self._check_file(lock_fd)
            try:
                if self._native_effects is None:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    self._native_effects.assert_root(self.root, root_fd, lock_fd)
            except BlockingIOError:
                raise PilotJournalError("journal-busy") from None
            yield root_fd
        except OSError:
            raise PilotJournalError("storage-error") from None
        finally:
            if lock_fd is not None:
                os.close(lock_fd)
            if root_fd is not None:
                os.close(root_fd)
            if parent_fd is not None:
                os.close(parent_fd)

    def _write_new(self, root_fd: int, name: str, value: dict[str, Any]) -> None:
        data = _canonical(value)
        if len(data) > _MAX_RECORD_BYTES:
            raise PilotJournalError("invalid-record")
        if self._native_effects is not None:
            self._native_effects.write_new(self.root, name, data)
            return
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root_fd)
        except FileExistsError:
            raise PilotJournalError("already-reserved") from None
        # Keep even a partial file if writing/fsync fails: a failed operation
        # must never free an identifier for an automatic replay.
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(root_fd)

    def _read(self, root_fd: int, name: str, *, optional=False) -> dict[str, Any] | None:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
        except FileNotFoundError:
            if optional:
                return None
            raise PilotJournalError("unresolved-storage") from None
        try:
            self._check_file(fd)
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(_MAX_RECORD_BYTES + 1)
            if len(data) > _MAX_RECORD_BYTES:
                raise PilotJournalError("invalid-record")
            def invalid_constant(value):
                raise PilotJournalError("invalid-record")
            value = json.loads(data, parse_constant=invalid_constant)
            if not isinstance(value, dict):
                raise PilotJournalError("invalid-record")
            return value
        except (ValueError, UnicodeError) as exc:
            if isinstance(exc, PilotJournalError):
                raise
            raise PilotJournalError("invalid-record") from None
        finally:
            os.close(fd)

    def _assert_unused(self, root_fd: int, handle: PilotExecutionHandle) -> None:
        # An execution index reserves its plan even if intent storage failed.
        # Checking only plan_<hash>.json would allow another ID after that crash.
        for name in os.listdir(root_fd):
            if not name.startswith("execution_") or not name.endswith(".json"):
                continue
            index = self._read(root_fd, name)
            try:
                prior = PilotExecutionHandle(index["execution_id"], index["plan_hash"], index["intent_hash"])
                _check_handle(prior)
            except (KeyError, TypeError):
                raise PilotJournalError("invalid-record") from None
            if index != {"schema_version": SCHEMA, "kind": "index", **prior.__dict__}:
                raise PilotJournalError("invalid-record")
            if name != "execution_" + prior.execution_id + ".json":
                raise PilotJournalError("identity-mismatch")
            if prior.execution_id == handle.execution_id or prior.plan_hash == handle.plan_hash:
                raise PilotJournalError("already-reserved")

    def reserve(self, *, batch, gate, approved_plan, approval_entry) -> PilotExecutionHandle:
        intent = _intent(batch, gate, approved_plan, approval_entry)
        handle = PilotExecutionHandle(gate.execution_id, gate.plan_hash, _digest(intent))
        index = {"schema_version": SCHEMA, "kind": "index", **handle.__dict__}
        with self._locked() as root_fd:
            self._assert_unused(root_fd, handle)
            self._write_new(root_fd, "execution_" + handle.execution_id + ".json", index)
            self._write_new(root_fd, "plan_" + handle.plan_hash + ".json", intent)
        return handle

    @staticmethod
    def _receipt_valid(receipt: dict[str, Any], marker_kind: str | None) -> bool:
        outcome, status = receipt.get("outcome"), receipt.get("http_status")
        if outcome == "not-sent":
            return marker_kind in (None, "no-send-stop") and status is None
        if marker_kind != "dispatch":
            return False
        if outcome == "accepted":
            return type(status) is int and 200 <= status < 300
        if outcome == "rejected":
            return type(status) is int and 400 <= status < 500 and status not in (408, 409, 429)
        if outcome == "unknown":
            return status is None or (type(status) is int and 100 <= status <= 599)
        return False

    def _records(self, root_fd: int, handle: PilotExecutionHandle):
        index = self._read(root_fd, "execution_" + handle.execution_id + ".json")
        if index != {"schema_version": SCHEMA, "kind": "index", **handle.__dict__}:
            raise PilotJournalError("identity-mismatch")
        intent = self._read(root_fd, "plan_" + handle.plan_hash + ".json")
        if (_digest(intent) != handle.intent_hash or intent.get("execution_id") != handle.execution_id
            or intent.get("plan_hash") != handle.plan_hash or intent.get("schema_version") != SCHEMA):
            raise PilotJournalError("identity-mismatch")
        records = []
        for kind in ("dispatch", "receipt"):
            value = self._read(root_fd, kind + "_" + handle.execution_id + ".json", optional=True)
            if value is not None:
                if (value.get("schema_version") != SCHEMA
                    or value.get("kind") not in (
                        ("dispatch", "no-send-stop") if kind == "dispatch" else ("receipt",))
                    or value.get("execution_id") != handle.execution_id or value.get("intent_hash") != handle.intent_hash
                    or value.get("provider_verification_required") is not True):
                    raise PilotJournalError("identity-mismatch")
                try:
                    if not _aware(_parse_datetime(value["recorded_at"])):
                        raise ValueError()
                except (KeyError, TypeError, ValueError):
                    raise PilotJournalError("invalid-record") from None
            records.append(value)
        dispatch, receipt = records
        if receipt is not None and not self._receipt_valid(
            receipt, dispatch["kind"] if dispatch is not None else None):
            raise PilotJournalError("invalid-record")
        return intent, dispatch, receipt

    def _marker(self, handle: PilotExecutionHandle, kind: str) -> dict[str, Any]:
        return {"schema_version": SCHEMA, "kind": kind, "execution_id": handle.execution_id,
                "intent_hash": handle.intent_hash, "recorded_at": _now(), "provider_verification_required": True}

    def start_dispatch(self, handle: PilotExecutionHandle) -> None:
        """Persist before transport; an exception prohibits sending or retrying."""
        _check_handle(handle)
        with self._locked() as root_fd:
            _, dispatch, receipt = self._records(root_fd, handle)
            if dispatch is not None or receipt is not None:
                raise PilotJournalError("execution-consumed")
            self._write_new(root_fd, "dispatch_" + handle.execution_id + ".json", self._marker(handle, "dispatch"))

    def start_no_send_stop(self, handle: PilotExecutionHandle) -> None:
        """Persist a no-send stop before the terminal receipt is attempted.

        The marker consumes this intent even if the receipt write later fails.
        It shares the dispatch marker slot but has a distinct kind, so it
        cannot be mistaken for an actual transport attempt.
        """
        _check_handle(handle)
        with self._locked() as root_fd:
            _, marker, receipt = self._records(root_fd, handle)
            if marker is not None or receipt is not None:
                raise PilotJournalError("execution-consumed")
            self._write_new(
                root_fd, "dispatch_" + handle.execution_id + ".json",
                self._marker(handle, "no-send-stop"))

    def record_receipt(self, handle: PilotExecutionHandle, *, outcome: str, http_status: int | None = None) -> None:
        """Only bounded response metadata; accepted does not mean verified."""
        _check_handle(handle)
        with self._locked() as root_fd:
            _, dispatch, receipt = self._records(root_fd, handle)
            if receipt is not None:
                raise PilotJournalError("receipt-exists")
            value = {**self._marker(handle, "receipt"), "outcome": outcome, "http_status": http_status}
            if not self._receipt_valid(
                value, dispatch["kind"] if dispatch is not None else None):
                raise PilotJournalError("invalid-receipt")
            self._write_new(root_fd, "receipt_" + handle.execution_id + ".json", value)

    def inspect(self, handle: PilotExecutionHandle) -> dict[str, Any]:
        _check_handle(handle)
        with self._locked() as root_fd:
            intent, dispatch, receipt = self._records(root_fd, handle)
        phase = "reserved"
        if dispatch is not None:
            phase = ("no-send-unresolved" if dispatch["kind"] == "no-send-stop"
                     else "dispatch-unresolved")
        if receipt is not None:
            phase = "accepted-unverified" if receipt["outcome"] == "accepted" else receipt["outcome"]
        return {"phase": phase, "intent": intent, "dispatch": dispatch, "receipt": receipt,
                "automatic_retry_allowed": False, "provider_verification_required": True}

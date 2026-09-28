"""Load one exact pilot approval package from a private GCP directory.

This reader validates storage and identity only. It cannot authorize a
provider call, reserve a journal, or turn on a live writer.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ratelette.approval_ledger import (
    APPROVAL_LEDGER_SCHEMA, ApprovalLedgerEntry, approval_entry_from_mapping,
    plan_hash,
)

_MAX_FILE = 1_048_576
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_ENTRY_KEYS = {
    "plan_id", "plan_hash", "approver", "decision", "decided_at",
    "evidence_refs", "note", "schema_version", "writes_enabled",
}


class PilotPackageError(ValueError):
    """Safe category only: never disclose private contents or paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotApprovalPackage:
    """Frozen JSON copies; the caller still needs a separate live approval."""

    _plan_json: bytes
    _entry_json: bytes
    plan_hash: str
    entry_hash: str

    def plan(self) -> dict[str, Any]:
        return json.loads(self._plan_json)

    def approval_entry(self) -> ApprovalLedgerEntry:
        return approval_entry_from_mapping(json.loads(self._entry_json))


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate-key")
        result[key] = value
    return result


def _loads(data: bytes) -> Any:
    def invalid_constant(_value: str) -> None:
        raise ValueError("invalid-number")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique,
                      parse_constant=invalid_constant)


def _private_root(path: str | Path) -> int:
    root = Path(path)
    if not root.is_absolute() or ".." in root.parts or root == Path("/"):
        raise PilotPackageError("package-root-unsafe")
    fd: int | None = None
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open("/", flags)
        parts = root.parts[1:]
        for index, part in enumerate(parts):
            info = os.fstat(fd)
            shared = (index < len(parts) - 1 and info.st_uid == 0
                      and bool(info.st_mode & stat.S_ISVTX))
            if (not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not shared)):
                raise PilotPackageError("package-root-unsafe")
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
            raise PilotPackageError("package-root-unsafe")
        result, fd = fd, None
        return result
    except OSError:
        raise PilotPackageError("package-root-unsafe") from None
    finally:
        if fd is not None:
            os.close(fd)


def _private_file(root_fd: int, name: str) -> bytes:
    if type(name) is not str or not _NAME.fullmatch(name):
        raise PilotPackageError("package-file-unsafe")
    fd: int | None = None
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=root_fd)
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
            or before.st_mode & 0o077 or before.st_nlink != 1
            or before.st_size > _MAX_FILE):
            raise PilotPackageError("package-file-unsafe")
        data = os.read(fd, _MAX_FILE + 1)
        after = os.fstat(fd)
        identity = lambda info: (info.st_dev, info.st_ino, info.st_size,
                                 info.st_mtime_ns, info.st_ctime_ns)
        if len(data) > _MAX_FILE or len(data) != before.st_size or identity(before) != identity(after):
            raise PilotPackageError("package-file-unstable")
        return data
    except OSError:
        raise PilotPackageError("package-file-unsafe") from None
    finally:
        if fd is not None:
            os.close(fd)


def load_pilot_approval_package(
    *, root: str | Path, plan_file: str, ledger_file: str,
    expected_plan_hash: str, expected_entry_hash: str, expected_approver: str,
) -> PilotApprovalPackage:
    """Require owner-supplied exact hashes and a unique approved ledger row.

    Expected hashes and approver must come from a separate trusted approval
    channel. Supplying values from these same files grants no authority.
    """
    if (type(expected_plan_hash) is not str or not _HASH.fullmatch(expected_plan_hash)
        or type(expected_entry_hash) is not str or not _HASH.fullmatch(expected_entry_hash)
        or type(expected_approver) is not str or not expected_approver.strip()
        or plan_file == ledger_file):
        raise PilotPackageError("package-reference-invalid")
    root_fd = _private_root(root)
    try:
        plan_data = _private_file(root_fd, plan_file)
        ledger_data = _private_file(root_fd, ledger_file)
    finally:
        os.close(root_fd)
    try:
        plan = _loads(plan_data)
        if (type(plan) is not dict or type(plan.get("id")) is not str
            or not plan["id"].strip() or plan_hash(plan) != expected_plan_hash):
            raise ValueError()
        rows = [_loads(line) for line in ledger_data.splitlines() if line.strip()]
        selected: list[ApprovalLedgerEntry] = []
        for row in rows:
            if (type(row) is not dict or set(row) != _ENTRY_KEYS
                or row["schema_version"] != APPROVAL_LEDGER_SCHEMA
                or row["writes_enabled"] is not False
                or any(type(row[key]) is not str for key in
                       ("plan_id", "plan_hash", "approver", "decision", "decided_at"))
                or type(row["evidence_refs"]) is not list
                or any(type(ref) is not str for ref in row["evidence_refs"])
                or (row["note"] is not None and type(row["note"]) is not str)):
                raise ValueError()
            entry = approval_entry_from_mapping(row)
            if entry.as_dict() != row:
                raise ValueError()
            if entry.plan_id == plan["id"] and entry.plan_hash == expected_plan_hash:
                selected.append(entry)
        if (len(selected) != 1 or selected[0].decision != "approved"
            or selected[0].approver != expected_approver
            or not selected[0].evidence_refs
            or plan_hash(selected[0].as_dict()) != expected_entry_hash):
            raise ValueError()
        return PilotApprovalPackage(
            json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
            json.dumps(selected[0].as_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
            expected_plan_hash, expected_entry_hash,
        )
    except (UnicodeError, json.JSONDecodeError, ValueError, TypeError,
            OverflowError, RecursionError):
        raise PilotPackageError("package-content-invalid") from None

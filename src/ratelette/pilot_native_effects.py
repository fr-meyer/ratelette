"""Private data-only effect client. Native owns each write and POST after pipe waits.

This is not an enabled bootstrap, permission store or owner-approval callback.
The fixed child inherits duplicates of native-owned root/lock descriptors. Never
LOCK_UN: the parent must retain the shared open descriptions until all effects
and child closure have settled. Replies describe completed native effects only.
"""
from __future__ import annotations

import base64
import fcntl
import json
import os
from pathlib import Path
import re
import stat
from typing import TextIO

SCHEMA = "ratelette.native_pilot_effects/v1"
MAX_RECORD = 1_048_576
MAX_FRAME = 1_500_000
MAX_EFFECTS = 128
_ROLES = {"approvals", "journal", "archive"}


class PilotNativeEffectError(ValueError):
    def __init__(self):
        super().__init__("pilot-native-effect-blocked-or-unresolved")


def _identity(fd):
    info = os.fstat(fd)
    return info.st_dev, info.st_ino


def _private(fd, *, directory=False):
    info = os.fstat(fd)
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or info.st_uid != os.getuid()
        or info.st_mode & 0o077 or (not directory and info.st_nlink != 1)):
        raise PilotNativeEffectError()


def _constant(_):
    raise PilotNativeEffectError()


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise PilotNativeEffectError()
        value[key] = item
    return value


class NativePilotEffects:
    """One operator-bound private session; no local record or HTTP writes."""

    def __init__(self, *, input_pipe: TextIO, output_pipe: TextIO,
                 attempt_id: str, inherited_roots: dict):
        self._closed = False
        self._roots = {}
        self._sequence = 0
        self._input, self._output = input_pipe, output_pipe
        self._attempt = attempt_id
        try:
            if (type(attempt_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", attempt_id)
                or type(inherited_roots) is not dict or set(inherited_roots) != _ROLES):
                raise ValueError()
            descriptors = set()
            for role in sorted(inherited_roots):
                path, root_fd, lock_fd = inherited_roots[role]
                if (type(root_fd) is not int or type(lock_fd) is not int
                    or min(root_fd, lock_fd) < 3 or root_fd == lock_fd
                    or descriptors.intersection((root_fd, lock_fd))):
                    raise ValueError()
                descriptors.update((root_fd, lock_fd))
                path = Path(path).absolute()
                if path != path.resolve() or path in self._roots:
                    raise ValueError()
                _private(root_fd, directory=True)
                _private(lock_fd)
                if (os.stat(path, follow_symlinks=False).st_dev,
                    os.stat(path, follow_symlinks=False).st_ino) != _identity(root_fd):
                    raise ValueError()
                # Same existing journal lock file, not a second mutex/authority store.
                check = os.open(".lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root_fd)
                try:
                    if _identity(check) != _identity(lock_fd):
                        raise ValueError()
                finally:
                    os.close(check)
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._roots[path] = (role, root_fd, lock_fd, _identity(root_fd), _identity(lock_fd))
            if len(self._roots) != 3 or any(a in b.parents for a in self._roots for b in self._roots if a != b):
                raise ValueError()
        except Exception:
            self._closed = True
            raise PilotNativeEffectError() from None

    def close(self):
        # Descriptors belong to the fixed launcher. Do not unlock shared OFDs.
        self._closed = True

    def assert_root(self, path, root_fd, lock_fd):
        try:
            owned = self._roots[Path(path).absolute()]
            _private(root_fd, directory=True)
            _private(lock_fd)
            _private(owned[1], directory=True)
            _private(owned[2])
            if (self._closed or _identity(root_fd) != owned[3]
                or _identity(lock_fd) != owned[4] or _identity(owned[1]) != owned[3]
                or _identity(owned[2]) != owned[4]):
                raise ValueError()
        except Exception:
            raise PilotNativeEffectError() from None

    def _request(self, operation, **fields):
        try:
            if self._closed or self._sequence >= MAX_EFFECTS:
                raise ValueError()
            self._sequence += 1
            frame = dict(schema_version=SCHEMA, kind="effect-request", attempt_id=self._attempt,
                         sequence=self._sequence, operation=operation, **fields)
            raw = json.dumps(frame, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
            if len(raw.encode()) > MAX_FRAME:
                raise ValueError()
            self._output.write(raw)
            self._output.flush()
            line = self._input.readline(MAX_FRAME + 1)
            if not line.endswith("\n") or len(line.encode()) > MAX_FRAME:
                raise ValueError()
            reply = json.loads(line, object_pairs_hook=_pairs,
                               parse_constant=_constant)
            if (type(reply) is not dict
                or set(reply) != {"schema_version", "kind", "attempt_id", "sequence", "status", "http_status"}
                or reply["schema_version"] != SCHEMA or reply["kind"] != "effect-result"
                or reply["attempt_id"] != self._attempt or type(reply["sequence"]) is not int
                or reply["sequence"] != self._sequence or reply["status"] != "committed"):
                raise ValueError()
            return reply["http_status"]
        except Exception:
            self._closed = True
            raise PilotNativeEffectError() from None

    def observe_owner(self):
        """Preparation observation only. No Python effect can follow this reply."""
        if self._request("observe") is not None:
            raise PilotNativeEffectError()
        return True

    def write_new(self, path, name, data):
        try:
            role, root_fd, lock_fd, _, _ = self._roots[Path(path).absolute()]
            self.assert_root(path, root_fd, lock_fd)
            if (type(name) is not str or not re.fullmatch(r"[a-z_]+[A-Za-z0-9_-]+\.json", name)
                or type(data) is not bytes or not 0 < len(data) <= MAX_RECORD):
                raise ValueError()
            status = self._request("write-new", role=role, name=name,
                                   data=base64.b64encode(data).decode("ascii"))
            if status is not None:
                raise ValueError()
        except Exception:
            self._closed = True
            raise PilotNativeEffectError() from None

    def post(self, method, path, body, timeout):
        from ratelette.pilot_journal import _canonical
        if method != "POST" or type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise PilotNativeEffectError()
        status = self._request("post", path=path, data=base64.b64encode(_canonical(body)).decode("ascii"))
        if type(status) is not int or not 100 <= status <= 599:
            self._closed = True
            raise PilotNativeEffectError()
        return status, None

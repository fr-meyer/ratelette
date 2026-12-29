"""One private operator-owned worker invocation; no CLI or listener registration.

The parent owns the child and both pipes. JSON and correlation IDs provide no
authentication. The fixed host bootstrap supplies all runner inputs and the
current native owner's final synchronous checker, never the incoming frame.
"""
from __future__ import annotations

import inspect
import json
import re
from typing import Callable, TextIO

from ratelette.pilot_runner import GuardedPilotResult, _require_native_authority

SCHEMA = "ratelette.native_pilot_bridge/v1"
MAX_FRAME_BYTES = 8192
MAX_AUTHORITY_CHECKS = 128
_ATTEMPT = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)


class PilotNativeBridgeError(ValueError):
    def __init__(self):
        super().__init__("pilot-native-bridge-blocked-or-unresolved")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PilotNativeBridgeError()
        result[key] = value
    return result


def _invalid_number(_):
    raise PilotNativeBridgeError()


def _read_frame(stream: TextIO) -> dict:
    line = stream.readline(MAX_FRAME_BYTES + 1)
    if not line.endswith("\n") or len(line.encode("utf-8")) > MAX_FRAME_BYTES:
        raise PilotNativeBridgeError()
    frame = json.loads(line, object_pairs_hook=_unique_pairs, parse_constant=_invalid_number)
    if type(frame) is not dict or frame.get("schema_version") != SCHEMA:
        raise PilotNativeBridgeError()
    return frame


def _write_frame(stream: TextIO, frame: dict) -> None:
    line = json.dumps(frame, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    if len(line.encode("utf-8")) > MAX_FRAME_BYTES:
        raise PilotNativeBridgeError()
    stream.write(line)
    stream.flush()


def serve_native_pilot_worker(
    *, bind_handler: Callable, input_pipe: TextIO, output_pipe: TextIO,
    current_native_authority: Callable[[], bool] | None = None,
    runtime_enabled: bool = False,
) -> bool:
    """Serve one invocation on the dedicated child's inherited private pipes.

    bind_handler binds fixed operator inputs to the supplied composite guard.
    Every asynchronous parent check is followed by the final live owner check
    inside this worker after the pipe wait. A queued True response alone can
    never authorize consumption, reservation or HTTP. Production must supply
    that actual owner interface; a constant checker belongs only in fixtures.
    Errors retain runner records and disclose only a fixed manual-review code.
    """
    attempt_id = None
    outcome = "blocked-or-unresolved"
    try:
        frame = _read_frame(input_pipe)
        if (set(frame) != {"schema_version", "kind", "attempt_id", "payload"}
            or frame["kind"] != "invoke" or type(frame["attempt_id"]) is not str
            or not _ATTEMPT.fullmatch(frame["attempt_id"]) or type(frame["payload"]) is not dict):
            raise PilotNativeBridgeError()
        attempt_id = frame["attempt_id"]
        if (runtime_enabled is not True or not callable(bind_handler)
            or not callable(current_native_authority)
            or inspect.iscoroutinefunction(current_native_authority)):
            raise PilotNativeBridgeError()
        sequence = 0

        def check_current_owner() -> bool:
            nonlocal sequence
            sequence += 1
            if sequence > MAX_AUTHORITY_CHECKS:
                raise PilotNativeBridgeError()
            _write_frame(output_pipe, dict(schema_version=SCHEMA, kind="authority-request",
                                          attempt_id=attempt_id, sequence=sequence))
            reply = _read_frame(input_pipe)
            if (set(reply) != {"schema_version", "kind", "attempt_id", "sequence", "allowed"}
                or reply["kind"] != "authority-response" or reply["attempt_id"] != attempt_id
                or type(reply["sequence"]) is not int or reply["sequence"] != sequence
                or reply["allowed"] is not True):
                raise PilotNativeBridgeError()
            # Pipe delivery can outlast the parent's observation. Ask the
            # current native owner again here, after that wait, with no cache.
            _require_native_authority(current_native_authority)
            return True

        handler = bind_handler(check_current_owner)
        result = handler(frame["payload"])
        if type(result) is not GuardedPilotResult or result.manual_review_required is not True:
            raise PilotNativeBridgeError()
        outcome = "manual-review-required"
    except Exception:
        pass
    if attempt_id is not None:
        try:
            _write_frame(output_pipe, dict(schema_version=SCHEMA, kind="complete",
                                          attempt_id=attempt_id, outcome=outcome))
        except Exception:
            return False
    return outcome == "manual-review-required"

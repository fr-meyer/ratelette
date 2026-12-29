"""Private disabled worker probe; no CLI, listener or live binding registration."""
from __future__ import annotations

import sys

from ratelette.pilot_native_bridge import serve_native_pilot_worker


def serve_disabled_worker() -> bool:
    """Read one private invocation and refuse before binding any runner inputs.

    There is deliberately no incoming or environment enablement selector and
    no bootstrap JSON read. Native-owner effects have not been installed for
    worker approval consumption/reservation; an IPC True cannot supply them.
    """
    def unavailable(_guard):
        raise ValueError("pilot-native-bootstrap-disabled")

    return serve_native_pilot_worker(
        bind_handler=unavailable, input_pipe=sys.stdin, output_pipe=sys.stdout,
        current_native_authority=None, runtime_enabled=False,
    )

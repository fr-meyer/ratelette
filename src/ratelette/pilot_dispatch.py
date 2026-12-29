"""Journal-bound PriceLabs transport boundary; no approval or scheduling authority."""
from __future__ import annotations

import math
import threading
from typing import Any, Callable

from ratelette.pilot_journal import (
    PilotExecutionHandle, PilotExecutionJournal, PilotJournalError, _canonical,
)


class PilotDispatchError(ValueError):
    """Safe category only; never include provider response or credentials."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class JournalBoundPriceLabsTransport:
    """One-use boundary for a writer that has already passed its live gates.

    The durable dispatch marker is saved immediately before invoking the
    supplied transport. An exception after that marker is an uncertain send.
    This adapter does not check approval authenticity, collect readback,
    create a gate, or authorize a direct call to its request method.
    """

    def __init__(
        self, *, journal: PilotExecutionJournal, handle: PilotExecutionHandle,
        delegate: Any, before_dispatch: Callable[[], None] | None = None,
    ) -> None:
        if (type(journal) is not PilotExecutionJournal
            or type(handle) is not PilotExecutionHandle
            or not callable(getattr(delegate, "request", None))
            or (before_dispatch is not None and not callable(before_dispatch))):
            raise PilotDispatchError("dispatch-input-invalid")
        self.journal = journal
        self.handle = handle
        self.delegate = delegate
        self.before_dispatch = before_dispatch
        self._lock = threading.Lock()
        self._attempted = False

    def _receipt(self, *, outcome: str, status: int | None) -> None:
        try:
            self.journal.record_receipt(
                self.handle, outcome=outcome, http_status=status)
        except (PilotJournalError, RecursionError):
            raise PilotDispatchError("receipt-unresolved") from None

    def mark_not_sent(self) -> None:
        """Consume a reserved intent after the writer refuses before transport.

        This is a terminal no-send record, not permission to try another
        writer or another execution. The caller must establish that no
        request reached this boundary; the journal itself cannot prove why
        the writer stopped.
        """
        if not self._lock.acquire(blocking=False):
            raise PilotDispatchError("dispatch-busy")
        try:
            if self._attempted:
                raise PilotDispatchError("dispatch-already-attempted")
            self._attempted = True
            # The journal validates and persists under one lock. A separate
            # inspection here could fail before the durable stop marker exists.
            try:
                self.journal.start_no_send_stop(self.handle)
            except (PilotJournalError, RecursionError):
                raise PilotDispatchError("stop-marker-unresolved") from None
            self._receipt(outcome="not-sent", status=None)
        finally:
            self._lock.release()

    def request(
        self, method: str, path: str, *, body: dict[str, Any],
        headers: dict[str, str], timeout: float,
    ) -> tuple[int, None]:
        if not self._lock.acquire(blocking=False):
            raise PilotDispatchError("dispatch-busy")
        try:
            if self._attempted:
                raise PilotDispatchError("dispatch-already-attempted")
            self._attempted = True
            try:
                saved = self.journal.inspect(self.handle)
            except (PilotJournalError, RecursionError):
                raise PilotDispatchError("journal-unavailable") from None
            if saved["phase"] != "reserved":
                raise PilotDispatchError("journal-not-reserved")
            try:
                expected = saved["intent"]["request"]
                actual = {"method": method, "path": path, "body": body}
                valid = (_canonical(actual) == _canonical(expected) and isinstance(headers, dict)
                         and isinstance(headers.get("X-API-Key"), str)
                         and bool(headers["X-API-Key"])
                         and type(timeout) in (float, int)
                         and math.isfinite(timeout) and timeout > 0)
            except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
                valid = False
            if not valid:
                raise PilotDispatchError("request-intent-mismatch")
            if self.before_dispatch is not None:
                try:
                    # Run after the writer's potentially slow provider reads,
                    # immediately before recording and entering transport.
                    self.before_dispatch()
                except Exception:
                    try:
                        self.journal.start_no_send_stop(self.handle)
                        self._receipt(outcome="not-sent", status=None)
                    except Exception:
                        raise PilotDispatchError("approval-stop-unresolved") from None
                    raise PilotDispatchError("approval-dispatch-blocked") from None
            try:
                self.journal.start_dispatch(self.handle)
            except (PilotJournalError, RecursionError):
                raise PilotDispatchError("dispatch-marker-unresolved") from None
            try:
                if self.before_dispatch is not None:
                    # A durable marker/fsync can outlast the window. Recheck
                    # before entering the delegate; retain an unknown receipt
                    # if this late refusal follows the dispatch marker.
                    self.before_dispatch()
                status, _response = self.delegate.request(
                    method, path, body=body, headers=headers, timeout=timeout)
            except Exception:
                self._receipt(outcome="unknown", status=None)
                raise PilotDispatchError("transport-outcome-unknown") from None
            if type(status) is not int or not 100 <= status <= 599:
                self._receipt(outcome="unknown", status=None)
                raise PilotDispatchError("transport-outcome-unknown")
            if 200 <= status < 300:
                self._receipt(outcome="accepted", status=status)
                # The provider body is not retained in writer results or logs.
                return status, None
            if 400 <= status < 500 and status not in (408, 409, 429):
                self._receipt(outcome="rejected", status=status)
                raise PilotDispatchError("transport-rejected")
            self._receipt(outcome="unknown", status=status)
            raise PilotDispatchError("transport-outcome-unknown")
        finally:
            self._lock.release()

"""Disabled-by-default supervised orchestration for a trusted GCP callback.

No CLI, agent tool, scheduler, WhatsApp connection or default HTTP transport
is registered here. A separately reviewed host adapter must supply trusted
channel metadata/configuration, pinned private inputs and explicit readers.
"""
from __future__ import annotations

from dataclasses import dataclass
import inspect
import math
import ssl
import threading
from typing import Callable
import urllib.error
import urllib.request

from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_before import check_pilot_before
from ratelette.pilot_collection import (
    GcpPilotEvidenceCollector, PL_ORIGIN, _NoRedirect, _PinnedPriceLabsClient,
)
from ratelette.pilot_decision_packet import PilotDecisionPacket
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_evidence_reader import PrivatePilotEvidenceBundle
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal, _canonical, _digest
from ratelette.pilot_live_approval import (
    PilotInboundWhatsAppMessage, PilotLiveApprovalStore, PilotWhatsAppRoute,
    check_pilot_decision_binding,
)
from ratelette import pilot_live_approval as _approval_clock
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pilot_reservation import reserve_pilot_prepared_intent
from ratelette.pilot_safety_reader import PrivatePilotSafetyReport
from ratelette.pilot_sequence import PilotSequenceAssessment, run_reserved_pilot_sequence
from ratelette.pilot_exact_batch import build_pilot_exact_minmax_batch
from ratelette.pricelabs_writer import PriceLabsLiveWriteGate, PriceLabsOverrideWriter, WRITE_USER_AGENT


class PilotRunnerError(ValueError):
    """Safe category only; retain private records for manual reconciliation."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _require_native_authority(current_native_authority: Callable[[], bool]) -> None:
    """Ask the trusted native owner now; a DTO or awaitable is no authority.

    The fixed host bridge owns this synchronous callback. It must obtain a
    current native account/sender/route decision, including after any private
    IPC wait, and refuse owner loss or uncertainty. Nothing is cached here.
    """
    try:
        result = current_native_authority()
        if inspect.iscoroutine(result):
            result.close()
        if result is not True:
            raise ValueError()
    except Exception:
        raise PilotRunnerError("pilot-native-authority-blocked") from None


class PinnedPilotPriceLabsTransport:
    """Pinned packet configuration without independent write authority.

    The runner creates an unshared dispatch delegate from this configuration.
    A caller retaining this object cannot enter HTTP through its public API.
    Pin the complete packet, including execution identity and window.
    """

    def __init__(self, *, packet: PilotDecisionPacket):
        try:
            if type(packet) is not PilotDecisionPacket:
                raise ValueError()
            data = packet.as_dict()
            request = data["request"]
            self._packet = packet
            self._start = _approval_clock._time(data["window_start"])
            self._end = _approval_clock._time(data["window_end"])
            self._request = _canonical(request)
            self.request_hash = _digest(request)
            self.assert_packet(packet)
        except Exception:
            raise PilotRunnerError("pilot-transport-input-blocked") from None

    def assert_packet(self, packet: PilotDecisionPacket) -> None:
        """Reject another decision even when it has an identical HTTP body."""
        try:
            if type(packet) is not PilotDecisionPacket or packet != self._packet:
                raise ValueError()
            data = packet.as_dict()
            if (_canonical(data) != packet._data or _digest(data) != packet.packet_hash
                or data["plan_hash"] != packet.plan_hash
                or data["approval_entry_hash"] != packet.entry_hash
                or data["execution_id"] != packet.execution_id
                or data["request_hash"] != packet.request_hash
                or self.request_hash != packet.request_hash
                or _digest(data["request"]) != packet.request_hash
                or self._request != _canonical(data["request"])
                or self._start != _approval_clock._time(data["window_start"])
                or self._end != _approval_clock._time(data["window_end"])
                or not self._start < self._end):
                raise ValueError()
        except Exception:
            raise PilotRunnerError("pilot-transport-packet-blocked") from None

    def request(self, method, path, *, body, headers, timeout):
        # Never expose the runner's dispatch capability on a supplied object.
        # This also blocks the interval after journaling but before delegation.
        raise PilotRunnerError("pilot-transport-direct-blocked")


def _build_pilot_write_opener():
    """Create HTTP state exclusive to one private dispatch capability.

    No supplied transport, argument, configuration or environment hook can
    inject an opener. Offline tests replace this private function with mocks.
    """
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))


class _BoundPilotPriceLabsTransport:
    """Private one-attempt capability, retained only by the runner boundary."""

    def __init__(self, *, packet: PilotDecisionPacket, credentials: PriceLabsCredentials,
                 before_open: Callable[[], None], native_effects=None):
        if (type(credentials) is not PriceLabsCredentials
            or type(credentials.credential) is not str or not credentials.credential
            or not callable(before_open)):
            raise PilotRunnerError("pilot-transport-guard-blocked")
        data = packet.as_dict()
        self._request = _canonical(data["request"])
        self._start = _approval_clock._time(data["window_start"])
        self._end = _approval_clock._time(data["window_end"])
        self._headers = {"Accept": "application/json", "Content-Type": "application/json",
                         "User-Agent": WRITE_USER_AGENT, "X-API-Key": credentials.credential}
        self._before_open = before_open
        self._native_effects = native_effects
        self._opener = _build_pilot_write_opener() if native_effects is None else None
        self._lock = threading.Lock()
        self._attempted = False

    def request(self, method, path, *, body, headers, timeout):
        if not self._lock.acquire(blocking=False):
            raise PilotRunnerError("pilot-transport-already-attempted")
        try:
            if self._attempted:
                raise PilotRunnerError("pilot-transport-already-attempted")
            # This claim is never released, including a late refusal or an
            # unsealed receipt. A retained delegate cannot open another POST.
            self._attempted = True
            try:
                if (_canonical({"method": method, "path": path, "body": body}) != self._request
                    or type(headers) is not dict or headers != self._headers
                    or type(timeout) not in (int, float) or not math.isfinite(timeout)
                    or not 0 < timeout <= 30):
                    raise ValueError()
                if self._native_effects is not None:
                    self._before_open()
                    if not self._start <= _approval_clock._utc_now() < self._end:
                        raise ValueError()
                    return self._native_effects.post(method, path, body, timeout)
                url = PL_ORIGIN + path
                request = urllib.request.Request(url, data=_canonical(body), headers=self._headers, method=method)
                # Recheck the exact approval, handle and unresolved dispatch
                # phase after construction, immediately before HTTP opening.
                self._before_open()
                if not self._start <= _approval_clock._utc_now() < self._end:
                    raise ValueError()
                with self._opener.open(request, timeout=timeout) as response:
                    if response.geturl() != url or type(response.status) is not int:
                        raise ValueError()
                    return response.status, None
            except urllib.error.HTTPError as error:
                # Never retain a raw body or release this one-attempt claim.
                status, origin = error.code, error.geturl()
                error.close()
                if origin == url and type(status) is int and 400 <= status <= 599:
                    return status, None
                raise PilotRunnerError("pilot-transport-unresolved") from None
            except Exception:
                raise PilotRunnerError("pilot-transport-unresolved") from None
        finally:
            self._lock.release()


class _PinnedPilotWriterReaders:
    """Repeat exact scoped pinned reads for the existing writer's preflight."""

    def __init__(self, *, collector, package, reason, before_read=None):
        self.collector, self.package = collector, package
        self.batch = build_pilot_exact_minmax_batch(package=package, reason=reason)
        self.before_read = before_read

    def overrides(self, *, pms, listing_id):
        if pms != self.collector.pms or listing_id != self.collector.listing_id:
            raise PilotRunnerError("pilot-reader-scope-blocked")
        client = _PinnedPriceLabsClient(self.collector.credentials, listing_id=listing_id,
                                       pms=pms, timeout=self.collector.timeout)
        if self.before_read is not None:
            self.before_read()
        return client.overrides(pms=pms, listing_id=listing_id)

    def read_current_state(self, *, pms, listing_id, exact_dates):
        if (pms != self.collector.pms or listing_id != self.collector.listing_id
            or exact_dates != self.batch.dates()):
            raise PilotRunnerError("pilot-reader-scope-blocked")
        if self.before_read is not None:
            self.before_read()
        before = self.collector.collect(stay_date=exact_dates[0], phase="before")
        check_pilot_before(package=self.package, batch=self.batch, before=before)
        data = before.as_dict()
        return data["nowistay_state"], data["pricelabs_state"]


@dataclass(frozen=True)
class GuardedPilotResult:
    packet_hash: str
    approval_hash: str
    handle: PilotExecutionHandle
    sequence: PilotSequenceAssessment
    manual_review_required: bool = True
    provider_verified: bool = False
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    live_pilot_complete: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    automation_ready: bool = False


def run_guarded_pilot(
    *, packet: PilotDecisionPacket, package: PilotApprovalPackage, reason: str,
    route: PilotWhatsAppRoute, message: PilotInboundWhatsAppMessage,
    approvals: PilotLiveApprovalStore, journal: PilotExecutionJournal,
    collector: GcpPilotEvidenceCollector, archive: PilotEvidenceArchive,
    safety: PrivatePilotSafetyReport, evidence: PrivatePilotEvidenceBundle,
    credentials: PriceLabsCredentials, transport: PinnedPilotPriceLabsTransport,
    runtime_enabled: bool = False,
    current_native_authority: Callable[[], bool] | None = None,
    native_effects=None,
) -> GuardedPilotResult:
    """Consume one exact decision, reserve once, dispatch once, archive once.

    runtime_enabled is trusted operator configuration; message text cannot
    enable it. Failures after consumption retain the decision and any before,
    binding or journal files. They never authorize another invocation.
    The source adapter cannot authenticate arbitrary caller-supplied metadata.
    """
    if runtime_enabled is not True:
        raise PilotRunnerError("pilot-runner-disabled")
    if (not callable(current_native_authority)
        or inspect.iscoroutinefunction(current_native_authority)):
        raise PilotRunnerError("pilot-native-authority-required")
    from ratelette.pilot_native_effects import NativePilotEffects
    contexts = tuple(getattr(store, "_native_effects", None) for store in (
        getattr(approvals, "_storage", None), journal, getattr(archive, "_storage", None)))
    if native_effects is not None or any(context is not None for context in contexts):
        if (type(native_effects) is not NativePilotEffects
            or any(context is not native_effects for context in contexts)):
            raise PilotRunnerError("pilot-native-effect-context-blocked")
    try:
        if (type(approvals) is not PilotLiveApprovalStore
            or type(journal) is not PilotExecutionJournal
            or type(collector) is not GcpPilotEvidenceCollector
            or type(archive) is not PilotEvidenceArchive
            or type(safety) is not PrivatePilotSafetyReport
            or type(evidence) is not PrivatePilotEvidenceBundle
            or type(credentials) is not PriceLabsCredentials
            or not credentials.credential
            or type(transport) is not PinnedPilotPriceLabsTransport):
            raise ValueError()
        roots = (approvals.root, journal.root, archive.root)
        if len(set(roots)) != 3 or any(a in b.parents for a in roots for b in roots if a != b):
            raise ValueError()
        data = check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        transport.assert_packet(packet)
        scope = data["scope"]
        if (any(getattr(collector, k) != scope[k] for k in (
                "listing_id", "pms", "property_id", "currency"))
            or collector.credentials != credentials
            or safety.bound_plan_hash != package.plan_hash):
            raise ValueError()
    except Exception:
        raise PilotRunnerError("pilot-runner-input-blocked") from None

    # Consumption is durable before provider reads, including a failed before
    # observation. Shared roots enforce replay protection across processes.
    def assert_native_authority() -> None:
        _require_native_authority(current_native_authority)

    assert_native_authority()
    approval = approvals.consume(
        packet=packet, package=package, reason=reason, route=route, message=message,
        before_consume=assert_native_authority)
    try:
        check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        approvals.assert_consumed(approval)
        # Both durable consumption and its retained-record read can outlast
        # the window. Check again before starting the first provider read.
        check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        _require_native_authority(current_native_authority)
        check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        before = collector.collect(stay_date=scope["stay_date"], phase="before")
        # A completed observation belongs to this consumed attempt even if
        # collection or retention outlasts dispatch permission. Keep it for
        # reconciliation, then refuse expiry before reserving any execution.
        approvals.retain_before(approval=approval, before=before)
        check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        plan, entry = package.plan(), package.approval_entry()
        # The existing gate retains the plan ledger identity. The separate live
        # owner decision is enforced by this runner and the dispatch callback.
        gate = PriceLabsLiveWriteGate(
            live_write_approved=True, approved_by=entry.approver,
            approval_reference="approval-ledger:" + package.plan_hash,
            approved_at=entry.decided_at, plan_id=plan["id"], plan_hash=package.plan_hash,
            execution_id=packet.execution_id, after_snapshot_path=data["after_snapshot_path"],
            exact_dates=[scope["stay_date"]])
        _require_native_authority(current_native_authority)
        check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        reserved = reserve_pilot_prepared_intent(
            package=package, reason=reason, before=before, safety=safety,
            evidence=evidence, gate=gate, journal=journal)
        assert_native_authority()
        check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
        approvals.bind_execution(approval=approval, handle=reserved.handle, before=before)

        def assert_live_decision() -> None:
            check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
            transport.assert_packet(packet)
            approvals.assert_execution(approval=approval, handle=reserved.handle, before=before)
            check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
            _require_native_authority(current_native_authority)
            check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)

        assert_live_decision()

        def assert_http_open() -> None:
            assert_live_decision()
            saved = journal.inspect(reserved.handle)
            if (saved["phase"] != "dispatch-unresolved"
                or _digest(saved["intent"]["request"]) != packet.request_hash):
                raise PilotRunnerError("pilot-dispatch-record-blocked")
            # The journal read and its locks can outlast an owner decision.
            # This is the last owner check after HTTP request construction.
            _require_native_authority(current_native_authority)

        # Do not store or return this capability on the caller-supplied object.
        # Only the journal boundary receives it; credentials/headers are pinned
        # independently of the incoming writer request.
        delegate = _BoundPilotPriceLabsTransport(
            packet=packet, credentials=credentials, before_open=assert_http_open,
            native_effects=native_effects)
        boundary = JournalBoundPriceLabsTransport(
            journal=journal, handle=reserved.handle, delegate=delegate,
            before_dispatch=assert_live_decision)
        readers = _PinnedPilotWriterReaders(
            collector=collector, package=package, reason=reason,
            before_read=assert_live_decision)
        writer = PriceLabsOverrideWriter(
            credentials, transport=boundary, live_reader=readers,
            preflight_reader=readers, writes_enabled=True)
        sequence = run_reserved_pilot_sequence(
            package=package, reserved=reserved, before=before, journal=journal,
            boundary=boundary, writer=writer, gate=gate, collector=collector, archive=archive,
            before_after_collection=assert_native_authority)
        return GuardedPilotResult(packet.packet_hash, approval.approval_hash, reserved.handle, sequence)
    except Exception:
        raise PilotRunnerError("pilot-runner-attempt-unresolved") from None

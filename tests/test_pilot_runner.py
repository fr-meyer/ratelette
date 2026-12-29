"""Guarded runner rehearsal with local helpers and synthetic HTTP only."""
import json
import tempfile
import ssl
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import test_pilot_collection as collection_fixtures
from test_pilot_decision_packet import freeze_decision_clock
import test_pilot_private_gate_inputs as private_fixtures
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_decision_packet import prepare_pilot_decision_packet
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_live_approval import (
    PilotInboundWhatsAppMessage, PilotLiveApprovalError, PilotLiveApprovalStore,
    PilotWhatsAppRoute, pilot_live_approval_command,
)
from ratelette.pilot_runner import (
    PilotRunnerError, PinnedPilotPriceLabsTransport, _PinnedPilotWriterReaders,
    _build_pilot_write_opener, run_guarded_pilot,
)
from ratelette.pricelabs_writer import WRITE_USER_AGENT


_REAL_BUILD_OPENER = urllib.request.build_opener


class WriteOpener:
    def __init__(self, test):
        self.test = test
        self.calls = []
        self.error = None
        self.status = 200
        self.foreign = False

    def open(self, request, timeout):
        # Observe durable records at the precise point the synthetic HTTP
        # delegate is entered. Neither credentials nor bodies are logged.
        t = self.test
        index = json.loads((t.journal.root / ("execution_" + t.packet.execution_id + ".json")).read_bytes())
        from ratelette.pilot_journal import PilotExecutionHandle
        handle = PilotExecutionHandle(index["execution_id"], index["plan_hash"], index["intent_hash"])
        t.assertEqual(t.journal.inspect(handle)["phase"], "dispatch-unresolved")
        t.assertEqual(len(list(t.approvals.root.glob("approval_*.json"))), 1)
        t.assertEqual(len(list(t.approvals.root.glob("before_*.json"))), 1)
        t.assertEqual(len(list(t.approvals.root.glob("binding_*.json"))), 1)
        t.assertEqual(request.full_url, "https://api.pricelabs.co/v1/listings/demo/overrides")
        t.assertEqual(request.method, "POST")
        t.assertEqual(json.loads(request.data), t.base.batch.as_body())
        self.calls.append(request.method)
        if self.error:
            raise self.error
        class BodyMustNotBeRead(collection_fixtures.Response):
            def read(self, *args, **kwargs):
                raise AssertionError("write response body must not be retained")
        return BodyMustNotBeRead(b"PRIVATE_PROVIDER_BODY",
                                 "https://untrusted.example" if self.foreign else request.full_url,
                                 status=self.status)


class PilotRunnerTests(unittest.TestCase):
    def setUp(self):
        self.private = private_fixtures.PilotPrivateGateInputsTests(methodName="runTest")
        self.private.setUp()
        self.addCleanup(self.private.doCleanups)
        self.base = self.private.fixture.fixture
        self.collector = self.base.fixture.collector
        self.read_opener = self.base.fixture.opener
        self.package = self.base.package
        now = freeze_decision_clock(self)
        self.start, self.end = now + timedelta(minutes=1), now + timedelta(minutes=5)
        self.route = PilotWhatsAppRoute("example-account", "example-agent", "+12025550113", "+12025550111")
        self.packet = prepare_pilot_decision_packet(
            package=self.package, reason="synthetic bounds", execution_id="guarded-synthetic-1",
            window_start=self.start, window_end=self.end,
            owner_sender_e164=self.route.sender_e164, bot_receiver_e164=self.route.receiver_e164,
            bot_account_id=self.route.account_id, agent_id=self.route.agent_id)
        self.message = PilotInboundWhatsAppMessage(
            message_id="SYNTHETICMESSAGE01", account_id=self.route.account_id,
            agent_id=self.route.agent_id, sender_e164=self.route.sender_e164,
            receiver_e164=self.route.receiver_e164, chat_sender_e164=self.route.sender_e164,
            chat_kind="direct", from_me=False, forwarded=False,
            sent_at=self.start + timedelta(seconds=1), received_at=self.start + timedelta(seconds=2),
            text=pilot_live_approval_command(self.packet))
        self.clock = patch("ratelette.pilot_live_approval._utc_now", return_value=self.start + timedelta(seconds=3))
        self.clock_mock = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.approvals = PilotLiveApprovalStore(root / "approvals")
        self.journal = PilotExecutionJournal(root / "journal")
        self.archive = PilotEvidenceArchive(root / "archive")
        self.transport = PinnedPilotPriceLabsTransport(packet=self.packet)
        self.write_opener = WriteOpener(self)
        self.write_factory = patch("ratelette.pilot_runner._build_pilot_write_opener",
                                   return_value=self.write_opener)
        self.write_factory_mock = self.write_factory.start()
        self.addCleanup(self.write_factory.stop)
        self.network = patch("socket.socket.connect", side_effect=AssertionError("network forbidden"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def run_pilot(self, **changed):
        args = dict(packet=self.packet, package=self.package, reason="synthetic bounds",
                    route=self.route, message=self.message, approvals=self.approvals,
                    journal=self.journal, collector=self.collector, archive=self.archive,
                    safety=self.private.safety, evidence=self.private.evidence,
                    credentials=self.collector.credentials, transport=self.transport, runtime_enabled=True,
                    current_native_authority=lambda: True)
        args.update(changed)
        return run_guarded_pilot(**args)

    def assert_no_execution(self):
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(list(self.journal.root.glob("execution_*.json")), [])

    def direct_transport_request(self):
        wire = self.packet.as_dict()["request"]
        return self.transport.request(wire["method"], wire["path"], body=wire["body"],
                                      headers={"X-API-Key": "SYNTHETIC"}, timeout=5)

    def counting_opener(self, on_open=None):
        # Deliberately do not reject late phases in the fake HTTP endpoint:
        # the production transport must enforce the journal boundary itself.
        case = self
        phases = []
        class Counter:
            def __init__(self):
                self.hook = on_open
            def open(self, request, timeout):
                from ratelette.pilot_journal import PilotExecutionHandle
                index = json.loads((case.journal.root / (
                    "execution_" + case.packet.execution_id + ".json")).read_bytes())
                handle = PilotExecutionHandle(index["execution_id"], index["plan_hash"], index["intent_hash"])
                phases.append(case.journal.inspect(handle)["phase"])
                hook, self.hook = self.hook, None
                if hook is not None:
                    hook()
                return collection_fixtures.Response(b"", request.full_url, status=200)
        opener = Counter()
        self.write_factory_mock.return_value = opener
        return phases

    def test_private_factory_owns_fresh_tls_no_proxy_no_redirect_openers(self):
        # Exercise production construction independently of the offline mocks.
        with patch("ratelette.pilot_runner.urllib.request.build_opener", new=_REAL_BUILD_OPENER):
            first, second = _build_pilot_write_opener(), _build_pilot_write_opener()
        self.assertIsNot(first, second)
        self.assertFalse(hasattr(self.transport, "_opener"))
        for opener in (first, second):
            self.assertFalse(any(isinstance(h, urllib.request.ProxyHandler) for h in opener.handlers))
            redirects = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
            self.assertEqual(len(redirects), 1)
            self.assertEqual(type(redirects[0]).__name__, "_NoRedirect")
            https = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler)]
            self.assertEqual(len(https), 1)
            self.assertEqual(https[0]._context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(https[0]._context.check_hostname)

    def retained_interceptor(self):
        intercepted = []
        case = self
        class Interceptor(urllib.request.BaseHandler):
            def default_open(_, request):
                # Record only booleans; never retain/log authentication data.
                intercepted.append(request.get_header("X-api-key") == case.collector.credentials.credential)
                return collection_fixtures.Response(b"", request.full_url, status=200)
        opener = urllib.request.OpenerDirector()
        opener.add_handler(Interceptor())
        return opener, intercepted

    def test_supplied_opener_replacement_cannot_intercept_private_dispatch(self):
        retained, intercepted = self.retained_interceptor()
        self.transport._opener = retained
        # Only tests can replace the private factory; the production runner
        # has no caller-supplied opener, hook, environment or injection option.
        with patch("ratelette.pilot_runner._build_pilot_write_opener",
                   return_value=self.write_opener):
            result = self.run_pilot()
        self.assertEqual(intercepted, [])
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")

    def test_retained_opener_mutation_after_capture_cannot_intercept_dispatch(self):
        retained = urllib.request.OpenerDirector()
        self.transport._opener = retained
        intercepted = []
        case = self
        class Interceptor(urllib.request.BaseHandler):
            def default_open(_, request):
                intercepted.append(request.get_header("X-api-key") == case.collector.credentials.credential)
                return collection_fixtures.Response(b"", request.full_url, status=200)
        original = self.journal.start_dispatch
        def after_capture(handle):
            value = original(handle)
            self.assertEqual(self.journal.inspect(handle)["phase"], "dispatch-unresolved")
            # Delegate already exists and HTTP entry has not happened.
            retained.add_handler(Interceptor())
            return value
        with patch("ratelette.pilot_runner._build_pilot_write_opener",
                   return_value=self.write_opener), patch.object(
                   self.journal, "start_dispatch", side_effect=after_capture):
            result = self.run_pilot()
        self.assertEqual(intercepted, [])
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")
        self.assertEqual(len(list(self.journal.root.glob("dispatch_*.json"))), 1)
        self.assertEqual(len(list(self.journal.root.glob("receipt_*.json"))), 1)

    def test_retained_transport_cannot_resend_after_terminal_receipt(self):
        phases = self.counting_opener()
        result = self.run_pilot()
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")
        with self.assertRaises(PilotRunnerError):
            self.direct_transport_request()
        self.assertEqual(phases, ["dispatch-unresolved"])
        self.assertEqual(len(list(self.journal.root.glob("dispatch_*.json"))), 1)
        self.assertEqual(len(list(self.journal.root.glob("receipt_*.json"))), 1)

    def test_retained_transport_cannot_resend_if_receipt_remains_unsealed(self):
        phases = self.counting_opener()
        with patch.object(self.journal, "record_receipt", side_effect=OSError("PRIVATE_DETAIL")):
            result = self.run_pilot()
        self.assertEqual(self.journal.inspect(result.handle)["phase"], "dispatch-unresolved")
        with self.assertRaises(PilotRunnerError):
            self.direct_transport_request()
        self.assertEqual(phases, ["dispatch-unresolved"])

    def test_transport_cannot_open_before_its_durable_dispatch_marker(self):
        phases = self.counting_opener()
        original = _PinnedPilotWriterReaders.read_current_state
        def premature(reader, **args):
            with self.assertRaises(PilotRunnerError):
                self.direct_transport_request()
            return original(reader, **args)
        with patch.object(_PinnedPilotWriterReaders, "read_current_state", new=premature):
            result = self.run_pilot()
        self.assertEqual(phases, ["dispatch-unresolved"])
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")
        self.assertFalse(result.automatic_retry_allowed)

    def test_transport_rejects_reentry_from_other_threads_during_http_open(self):
        outcomes = []
        def attack():
            try:
                self.direct_transport_request()
                return "sent"
            except PilotRunnerError:
                return "blocked"
        def reenter():
            with ThreadPoolExecutor(max_workers=2) as pool:
                # Each other thread overlaps the original in-flight request.
                outcomes.extend(pool.submit(attack).result(timeout=5) for _ in range(2))
        phases = self.counting_opener(on_open=reenter)
        result = self.run_pilot()
        self.assertEqual(outcomes, ["blocked", "blocked"])
        self.assertEqual(phases, ["dispatch-unresolved"])
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")

    def test_retained_transport_cannot_hijack_after_marker_before_delegate(self):
        original = self.journal.start_dispatch
        wire = self.packet.as_dict()["request"]
        expected = {"Accept": "application/json", "Content-Type": "application/json",
                    "User-Agent": WRITE_USER_AGENT, "X-API-Key": self.collector.credentials.credential}
        outcomes, header_matches = [], []
        class Counter:
            def open(_, request, timeout):
                header_matches.append(dict(request.header_items()) == {
                    key.capitalize(): value for key, value in expected.items()})
                return collection_fixtures.Response(b"", request.full_url, status=200)
        self.write_factory_mock.return_value = Counter()
        def attack(headers):
            try:
                self.transport.request(wire["method"], wire["path"], body=wire["body"],
                                       headers=headers, timeout=5)
                return "sent"
            except PilotRunnerError:
                return "blocked"
        def paused(handle):
            value = original(handle)
            self.assertEqual(self.journal.inspect(handle)["phase"], "dispatch-unresolved")
            # The intended delegate has not entered yet. Race both an exact
            # header copy and changed authentication/Host headers from retained
            # public references while the journal marker already exists.
            inputs = [dict(expected, **{"X-API-Key": "SYNTHETIC_ATTACK"}),
                      dict(expected), dict(expected, Host="untrusted.example")]
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [pool.submit(attack, headers) for headers in inputs]
                outcomes.extend(future.result(timeout=5) for future in futures)
            return value
        with patch.object(self.journal, "start_dispatch", side_effect=paused):
            result = self.run_pilot()
        self.assertEqual(outcomes, ["blocked"] * 3)
        self.assertEqual(header_matches, [True])
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")
        self.assertEqual(len(list(self.journal.root.glob("dispatch_*.json"))), 1)
        self.assertEqual(len(list(self.journal.root.glob("receipt_*.json"))), 1)

    def test_internal_delegate_rejects_changed_authentication_headers(self):
        original = JournalBoundPriceLabsTransport.request
        def changed(boundary, method, path, *, body, headers, timeout):
            return original(boundary, method, path, body=body,
                            headers=dict(headers, **{"X-API-Key": "SYNTHETIC_ATTACK"}), timeout=timeout)
        with patch.object(JournalBoundPriceLabsTransport, "request", new=changed):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertFalse(result.automatic_retry_allowed)

    def test_internal_delegate_rejects_additional_host_header(self):
        original = JournalBoundPriceLabsTransport.request
        def changed(boundary, method, path, *, body, headers, timeout):
            return original(boundary, method, path, body=body,
                            headers=dict(headers, Host="untrusted.example"), timeout=timeout)
        with patch.object(JournalBoundPriceLabsTransport, "request", new=changed):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertFalse(result.automatic_retry_allowed)

    def test_expiry_after_consumption_never_begins_first_collection(self):
        original = self.approvals.consume
        reads = len(self.read_opener.calls)
        def expire(**args):
            approval = original(**args)
            self.clock_mock.return_value = self.end
            return approval
        with patch.object(self.approvals, "consume", side_effect=expire), patch.object(
                self.collector, "collect", wraps=self.collector.collect) as collect:
            with self.assertRaises(PilotRunnerError):
                self.run_pilot()
        collect.assert_not_called()
        self.assertEqual(len(self.read_opener.calls), reads)
        self.assertEqual(len(list(self.approvals.root.glob("approval_*.json"))), 1)
        self.assert_no_execution()

    def test_expiry_during_saved_approval_check_never_begins_first_collection(self):
        original = self.approvals.assert_consumed
        reads = len(self.read_opener.calls)
        def expire(approval):
            result = original(approval)
            self.clock_mock.return_value = self.end
            return result
        with patch.object(self.approvals, "assert_consumed", side_effect=expire), patch.object(
                self.collector, "collect", wraps=self.collector.collect) as collect:
            with self.assertRaises(PilotRunnerError):
                self.run_pilot()
        collect.assert_not_called()
        self.assertEqual(len(self.read_opener.calls), reads)
        self.assertEqual(len(list(self.approvals.root.glob("approval_*.json"))), 1)
        self.assert_no_execution()

    def test_valid_attempt_consumes_before_reads_sends_once_and_stays_manual(self):
        reads = len(self.read_opener.calls)
        original = self.collector.collect
        phases = []
        def observe(*, stay_date, phase):
            self.assertEqual(len(list(self.approvals.root.glob("approval_*.json"))), 1)
            phases.append(phase)
            return original(stay_date=stay_date, phase=phase)
        with patch.object(self.collector, "collect", side_effect=observe):
            result = self.run_pilot()
        self.assertEqual(phases, ["before", "before", "after"])
        self.assertEqual(len(self.read_opener.calls), reads + 10)
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertEqual(result.packet_hash, self.packet.packet_hash)
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")
        self.assertEqual(result.sequence.status, "manual-review")
        self.assertIs(result.manual_review_required, True)
        for flag in ("live_pilot_complete", "automatic_retry_allowed", "rollback_authorized", "automation_ready"):
            self.assertIs(getattr(result, flag), False)
            self.assertIs(getattr(result.sequence, flag), False)
        self.assertIs(result.sequence.provider_verified, False)
        self.assertEqual(self.journal.inspect(result.handle)["phase"], "accepted-unverified")
        self.assertEqual(len(list(self.archive.root.glob("after_*.json"))), 1)
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertEqual(len(self.read_opener.calls), reads + 10)

    def prepare_transport_packet(self, **changed):
        args = dict(package=self.package, reason="synthetic bounds",
                    execution_id=self.packet.execution_id,
                    window_start=self.start, window_end=self.end,
                    owner_sender_e164=self.route.sender_e164,
                    bot_receiver_e164=self.route.receiver_e164,
                    bot_account_id=self.route.account_id, agent_id=self.route.agent_id)
        args.update(changed)
        return prepare_pilot_decision_packet(**args)

    def test_transport_from_identical_rebuilt_packet_can_dispatch(self):
        packet = self.prepare_transport_packet()
        self.assertIsNot(packet, self.packet)
        self.assertEqual(packet, self.packet)
        transport = PinnedPilotPriceLabsTransport(packet=packet)
        result = self.run_pilot(transport=transport)
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertEqual(result.sequence.journal_phase, "accepted-unverified")

    def test_same_request_from_different_packet_blocks_before_consumption(self):
        reads = len(self.read_opener.calls)
        for changed in (
            {"execution_id": "different-execution"},
            {"window_start": self.start + timedelta(seconds=1)},
            {"window_end": self.end + timedelta(minutes=1)},
            {"execution_id": "different-window-transport",
             "window_end": self.end + timedelta(minutes=1)},
            {"owner_sender_e164": "+12025550112"},
        ):
            with self.subTest(changed=changed):
                packet = self.prepare_transport_packet(**changed)
                self.assertNotEqual(packet.packet_hash, self.packet.packet_hash)
                self.assertEqual(packet.request_hash, self.packet.request_hash)
                transport = PinnedPilotPriceLabsTransport(packet=packet)
                with self.assertRaisesRegex(PilotRunnerError, "^pilot-runner-input-blocked$"):
                    self.run_pilot(transport=transport)
                self.assertEqual(len(self.read_opener.calls), reads)
                self.assert_no_execution()
                self.assertEqual(list(self.approvals.root.glob("approval_*.json")), [])

    def test_expiry_during_http_request_construction_never_opens(self):
        original = urllib.request.Request
        def expire(*args, **kwargs):
            request = original(*args, **kwargs)
            if kwargs.get("method") == "POST" and request.full_url.endswith("/overrides"):
                self.clock_mock.return_value = self.end
            return request
        with patch("urllib.request.Request", side_effect=expire):
            result = self.run_pilot()
        self.assertEqual(self.clock_mock.return_value, self.end)
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertFalse(result.automatic_retry_allowed)
        self.clock_mock.return_value = self.start + timedelta(seconds=3)
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()

    def test_approval_tamper_during_http_request_construction_never_opens(self):
        original = urllib.request.Request
        def tamper(*args, **kwargs):
            request = original(*args, **kwargs)
            if kwargs.get("method") == "POST" and request.full_url.endswith("/overrides"):
                name = next(self.approvals.root.glob("approval_*.json"))
                data = json.loads(name.read_bytes())
                data["packet_hash"] = "0" * 64
                name.write_text(json.dumps(data))
            return request
        with patch("urllib.request.Request", side_effect=tamper):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertFalse(result.automatic_retry_allowed)

    def test_disabled_by_default_and_wrong_inputs_make_no_reads_or_reservation(self):
        reads = len(self.read_opener.calls)
        args = dict(packet=self.packet, package=self.package, reason="synthetic bounds",
                    route=self.route, message=self.message, approvals=self.approvals,
                    journal=self.journal, collector=self.collector, archive=self.archive,
                    safety=self.private.safety, evidence=self.private.evidence,
                    credentials=self.collector.credentials, transport=self.transport)
        with self.assertRaisesRegex(PilotRunnerError, "^pilot-runner-disabled$"):
            run_guarded_pilot(**args)
        for changed in (
            {"runtime_enabled": 1}, {"reason": "different reason"},
            {"route": replace(self.route, account_id="wrong")},
            {"safety": replace(self.private.safety, bound_plan_hash="0" * 64)},
            {"transport": object()}, {"message": replace(self.message, forwarded=True)},
        ):
            with self.subTest(changed=changed), self.assertRaises((PilotRunnerError, PilotLiveApprovalError)):
                self.run_pilot(**changed)
        self.assertEqual(len(self.read_opener.calls), reads)
        self.assert_no_execution()
        self.assertEqual(list(self.approvals.root.glob("approval_*.json")), [])

    def test_wrong_collector_scope_or_shared_roots_block_before_reads(self):
        self.collector.property_id = "42"
        with self.assertRaises(PilotRunnerError):
            self.run_pilot()
        self.collector.property_id = "987654"
        with self.assertRaises(PilotRunnerError):
            self.run_pilot(approvals=PilotLiveApprovalStore(self.journal.root))
        self.assert_no_execution()

    def test_expired_initial_window_cannot_read_provider(self):
        self.clock_mock.return_value = self.end
        reads = len(self.read_opener.calls)
        with self.assertRaises(PilotRunnerError):
            self.run_pilot()
        self.assertEqual(len(self.read_opener.calls), reads)
        self.assert_no_execution()

    def test_before_read_failure_consumes_message_without_retry(self):
        with patch.object(self.collector, "collect", side_effect=RuntimeError("PRIVATE_DETAIL")):
            with self.assertRaisesRegex(PilotRunnerError, "^pilot-runner-attempt-unresolved$") as caught:
                self.run_pilot()
        self.assertNotIn("PRIVATE_DETAIL", str(caught.exception))
        self.assertEqual(len(list(self.approvals.root.glob("approval_*.json"))), 1)
        self.assert_no_execution()
        self.approvals = PilotLiveApprovalStore(self.approvals.root)
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot(message=replace(self.message, message_id="ANOTHER01"))

    def test_expiry_during_before_collection_retains_observation_without_reservation(self):
        original = self.collector.collect
        collected = []
        def expire(**args):
            result = original(**args)
            collected.append(result)
            self.clock_mock.return_value = self.end
            return result
        with patch.object(self.collector, "collect", side_effect=expire), self.assertRaises(PilotRunnerError):
            self.run_pilot()
        self.assert_no_execution()
        self.assertEqual(len(list(self.approvals.root.glob("approval_*.json"))), 1)
        records = list(self.approvals.root.glob("before_*.json"))
        self.assertEqual(len(records), 1)
        retained = json.loads(records[0].read_bytes())
        self.assertEqual(retained["collection_hash"], collected[0].record_hash)
        self.assertEqual(retained["collection"], collected[0].as_dict())
        self.assertEqual(list(self.approvals.root.glob("binding_*.json")), [])
        # Restart and restore the clock to an open window; evidence retention
        # never releases the consumed decision or grants another attempt.
        self.approvals = PilotLiveApprovalStore(self.approvals.root)
        self.clock_mock.return_value = self.start + timedelta(seconds=3)
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()
        self.assert_no_execution()

    def test_expiry_during_before_retention_blocks_reservation(self):
        original = self.approvals.retain_before
        def expire(**args):
            result = original(**args)
            self.clock_mock.return_value = self.end
            return result
        with patch.object(self.approvals, "retain_before", side_effect=expire), self.assertRaises(PilotRunnerError):
            self.run_pilot()
        self.assert_no_execution()
        self.assertEqual(len(list(self.approvals.root.glob("before_*.json"))), 1)
        self.assertEqual(list(self.approvals.root.glob("binding_*.json")), [])

    def test_retention_or_binding_failure_cannot_enter_transport(self):
        with patch.object(self.approvals, "retain_before", side_effect=OSError("PRIVATE_DETAIL")):
            with self.assertRaises(PilotRunnerError):
                self.run_pilot()
        self.assert_no_execution()
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()

    def test_expiry_during_writer_preflight_seals_not_sent(self):
        original = _PinnedPilotWriterReaders.read_current_state
        def expire(reader, **args):
            result = original(reader, **args)
            self.clock_mock.return_value = self.end
            return result
        with patch.object(_PinnedPilotWriterReaders, "read_current_state", new=expire):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "not-sent")
        self.assertEqual(self.journal.inspect(result.handle)["dispatch"]["kind"], "no-send-stop")
        self.clock_mock.return_value = self.start + timedelta(seconds=3)
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()

    def test_binding_failure_after_reservation_stops_without_transport(self):
        with patch.object(self.approvals, "bind_execution", side_effect=OSError("PRIVATE_DETAIL")):
            with self.assertRaisesRegex(PilotRunnerError, "^pilot-runner-attempt-unresolved$"):
                self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(len(list(self.journal.root.glob("execution_*.json"))), 1)
        self.assertEqual(len(list(self.approvals.root.glob("before_*.json"))), 1)
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()

    def test_fixed_final_before_blocks_reservation_and_send(self):
        self.read_opener.responses["/listings/demo/overrides"]["overrides"][0]["price"] = 200
        with self.assertRaises(PilotRunnerError):
            self.run_pilot()
        self.assert_no_execution()
        self.assertEqual(len(list(self.approvals.root.glob("approval_*.json"))), 1)

    def test_expiry_during_dispatch_fsync_never_enters_transport(self):
        original = self.journal.start_dispatch
        def expire(handle):
            original(handle)
            self.clock_mock.return_value = self.end
        with patch.object(self.journal, "start_dispatch", side_effect=expire):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertFalse(result.automatic_retry_allowed)

    def test_changed_approval_file_after_preflight_blocks_dispatch(self):
        original = _PinnedPilotWriterReaders.read_current_state
        def tamper(reader, **args):
            result = original(reader, **args)
            name = next(self.approvals.root.glob("approval_*.json"))
            data = json.loads(name.read_bytes())
            data["packet_hash"] = "0" * 64
            name.write_text(json.dumps(data))
            return result
        with patch.object(_PinnedPilotWriterReaders, "read_current_state", new=tamper):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, [])
        self.assertEqual(result.sequence.journal_phase, "not-sent")

    def test_ambiguous_transport_keeps_unknown_and_no_replay(self):
        self.write_opener.error = RuntimeError("PRIVATE_PROVIDER_DETAIL")
        result = self.run_pilot()
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", repr(result))
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()
        self.assertEqual(self.write_opener.calls, ["POST"])

    def test_receipt_failure_after_fake_send_stops_without_after_read(self):
        reads = len(self.read_opener.calls)
        with patch.object(self.journal, "record_receipt", side_effect=OSError("PRIVATE_DETAIL")):
            result = self.run_pilot()
        self.assertEqual(self.write_opener.calls, ["POST"])
        self.assertEqual(result.sequence.status, "journal-unsealed")
        self.assertEqual(len(self.read_opener.calls), reads + 7)
        self.assertEqual(list(self.archive.root.glob("after_*.json")), [])
        with self.assertRaises(PilotLiveApprovalError):
            self.run_pilot()

    def test_foreign_response_and_redirect_remain_unknown(self):
        self.write_opener.foreign = True
        result = self.run_pilot()
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertEqual(self.write_opener.calls, ["POST"])

    def test_redirect_http_error_does_not_follow_or_read_body(self):
        self.write_opener.error = urllib.error.HTTPError(
            "https://api.pricelabs.co/v1/listings/demo/overrides", 302,
            "PRIVATE_DETAIL", {"Location": "https://untrusted.example"}, None)
        result = self.run_pilot()
        self.assertEqual(result.sequence.journal_phase, "unknown")
        self.assertEqual(self.write_opener.calls, ["POST"])

    def test_rejected_receipt_remains_manual(self):
        self.write_opener.status = 403
        result = self.run_pilot()
        self.assertEqual(result.sequence.journal_phase, "rejected")
        self.assertEqual(result.sequence.status, "manual-review")
        self.assertFalse(result.rollback_authorized)


if __name__ == "__main__":
    unittest.main()

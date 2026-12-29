"""Current owner revocation through the real guarded runner; fake HTTP only."""
import json
import os
import unittest
import urllib.request
from unittest.mock import patch

import test_pilot_native_ingress as native_fixture
from ratelette.pilot_collection import PL_ORIGIN
from ratelette.pilot_native_ingress import bind_native_pilot_handler
from ratelette.pilot_runner import run_guarded_pilot


class PilotNativeAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.native = native_fixture.PilotNativeIngressTests(methodName="runTest")
        self.native.setUp()
        self.addCleanup(self.native.doCleanups)
        self.f = self.native.fixture
        # The shared fixture prepares private before evidence before this test.
        # Retain those calls and compare only effects of the attempted ingress.
        self.initial_reads = list(self.f.read_opener.calls)
        self.allowed = True
        self.checks = 0

    def current_owner(self):
        self.checks += 1
        return self.allowed

    def inputs(self):
        f = self.f
        return dict(packet=f.packet, package=f.package, reason="synthetic bounds",
                    approvals=f.approvals, journal=f.journal, archive=f.archive,
                    collector=f.collector, safety=f.private.safety,
                    evidence=f.private.evidence, credentials=f.collector.credentials,
                    transport=f.transport)

    def handler(self, guard=None):
        return bind_native_pilot_handler(
            route=self.f.route, runtime_enabled=True,
            current_native_authority=self.current_owner if guard is None else guard,
            **self.inputs())

    def attempt(self):
        try:
            return self.handler()(self.native.payload)
        except ValueError:
            return None

    def phase(self):
        index = json.loads((self.f.journal.root / (
            "execution_" + self.f.packet.execution_id + ".json")).read_bytes())
        from ratelette.pilot_journal import PilotExecutionHandle
        handle = PilotExecutionHandle(index["execution_id"], index["plan_hash"], index["intent_hash"])
        return self.f.journal.inspect(handle)["phase"]

    def assert_no_consumption(self):
        self.assertEqual(self.native.count(), 0)
        self.assertEqual(self.f.read_opener.calls, self.initial_reads)
        self.assertEqual(list(self.f.approvals.root.glob("approval_*.json")), [])
        self.assertEqual(list(self.f.journal.root.glob("execution_*.json")), [])

    def assert_consumed_no_replay(self):
        self.assertEqual(len(list(self.f.approvals.root.glob("approval_*.json"))), 1)
        calls = self.native.count()
        reads = len(self.f.read_opener.calls)
        self.allowed = True
        with self.assertRaises(ValueError):
            self.handler()(self.native.payload)
        self.assertEqual(self.native.count(), calls)
        self.assertEqual(len(self.f.read_opener.calls), reads)

    def revoke_after(self, operation):
        def revoked(*args, **kwargs):
            result = operation(*args, **kwargs)
            self.allowed = False
            return result
        return revoked

    def test_enabled_native_binding_requires_current_owner_callback(self):
        with self.assertRaisesRegex(ValueError, "native-current-authority-required"):
            bind_native_pilot_handler(route=self.f.route, runtime_enabled=True, **self.inputs())
        with self.assertRaisesRegex(ValueError, "pilot-native-authority-required"):
            run_guarded_pilot(route=self.f.route, message=self.f.message,
                              runtime_enabled=True, **self.inputs())
        self.assert_no_consumption()

    def test_disabled_binding_still_needs_no_owner_callback(self):
        handler = bind_native_pilot_handler(route=self.f.route, **self.inputs())
        with self.assertRaisesRegex(ValueError, "pilot-runner-disabled"):
            handler(self.native.payload)
        self.assert_no_consumption()

    def test_revoke_or_unknown_refuses_without_consumption_or_reads(self):
        for value in (False, None, 0, 1, "true", {"allowed": True}):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "pilot-native-authority-blocked"):
                    self.handler(lambda: value)(self.native.payload)
                self.assert_no_consumption()

    def test_owner_failure_discloses_no_private_error(self):
        def unavailable():
            raise OSError("PRIVATE_NATIVE_OWNER_DETAIL")
        with self.assertRaisesRegex(ValueError, "pilot-native-authority-blocked") as caught:
            self.handler(unavailable)(self.native.payload)
        self.assertNotIn("PRIVATE", str(caught.exception))
        self.assert_no_consumption()

    def test_async_or_awaitable_owner_is_not_current_authority(self):
        async def asynchronous():
            return True
        with self.assertRaisesRegex(ValueError, "native-current-authority-required"):
            self.handler(asynchronous)
        with self.assertRaisesRegex(ValueError, "pilot-native-authority-blocked"):
            self.handler(lambda: asynchronous())(self.native.payload)
        self.assert_no_consumption()

    def test_valid_current_owner_dispatches_once_without_completion_authority(self):
        result = self.handler()(self.native.payload)
        self.assertEqual(self.native.count(), 1)
        self.assertGreater(self.checks, 1)
        self.assertTrue(result.manual_review_required)
        self.assertFalse(result.source_authentication_proven)
        self.assertFalse(result.live_pilot_complete)
        self.assert_consumed_no_replay()

    def test_revoke_during_approval_scan_prevents_durable_consumption(self):
        original = os.listdir
        inode = self.f.approvals.root.stat().st_ino
        def scanned(path):
            result = original(path)
            if isinstance(path, int) and os.fstat(path).st_ino == inode:
                self.allowed = False
            return result
        with patch("ratelette.pilot_live_approval.os.listdir", side_effect=scanned):
            self.attempt()
        self.assert_no_consumption()

    def test_waiting_current_owner_read_cannot_consume_after_window_end(self):
        def waited():
            self.checks += 1
            if self.checks == 2:
                self.f.clock_mock.return_value = self.f.end
            return True
        with self.assertRaises(ValueError):
            self.handler(waited)(self.native.payload)
        self.assertEqual(self.checks, 2)
        self.assert_no_consumption()

    def test_waiting_owner_read_after_consumption_cannot_start_expired_collection(self):
        def waited():
            if list(self.f.approvals.root.glob("approval_*.json")):
                self.f.clock_mock.return_value = self.f.end
            return True
        with self.assertRaises(ValueError):
            self.handler(waited)(self.native.payload)
        self.assertEqual(self.f.read_opener.calls, self.initial_reads)
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_waiting_owner_read_after_retention_cannot_reserve_expired_execution(self):
        def waited():
            if list(self.f.approvals.root.glob("before_*.json")):
                self.f.clock_mock.return_value = self.f.end
            return True
        with self.assertRaises(ValueError):
            self.handler(waited)(self.native.payload)
        self.assertEqual(len(list(self.f.approvals.root.glob("before_*.json"))), 1)
        self.assertEqual(list(self.f.journal.root.glob("execution_*.json")), [])
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_after_consumption_stops_initial_read_and_preserves_decision(self):
        with patch.object(self.f.approvals, "consume", side_effect=self.revoke_after(self.f.approvals.consume)):
            self.attempt()
        self.assertEqual(self.f.read_opener.calls, self.initial_reads)
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_after_collection_retains_completed_evidence_without_reservation(self):
        with patch.object(self.f.collector, "collect", side_effect=self.revoke_after(self.f.collector.collect)):
            self.attempt()
        self.assertEqual(len(list(self.f.approvals.root.glob("before_*.json"))), 1)
        self.assertEqual(list(self.f.journal.root.glob("execution_*.json")), [])
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_after_reservation_prevents_binding_and_http(self):
        with patch.object(self.f.journal, "reserve", side_effect=self.revoke_after(self.f.journal.reserve)):
            self.attempt()
        self.assertEqual(self.phase(), "reserved")
        self.assertEqual(list(self.f.approvals.root.glob("binding_*.json")), [])
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_during_writer_preflight_seals_not_sent(self):
        original = self.f.collector.collect
        collections = []
        def preflight(**kwargs):
            result = original(**kwargs)
            collections.append(kwargs["phase"])
            if len(collections) == 2:
                self.allowed = False
            return result
        with patch.object(self.f.collector, "collect", side_effect=preflight):
            self.attempt()
        self.assertEqual(collections, ["before", "before"])
        self.assertEqual(self.phase(), "not-sent")
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_during_dispatch_fsync_seals_unknown_without_http(self):
        with patch.object(self.f.journal, "start_dispatch", side_effect=self.revoke_after(self.f.journal.start_dispatch)):
            self.attempt()
        self.assertEqual(self.phase(), "unknown")
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_during_http_request_construction_opens_no_http(self):
        request = urllib.request.Request
        target = PL_ORIGIN + self.f.packet.as_dict()["request"]["path"]
        def constructed(*args, **kwargs):
            result = request(*args, **kwargs)
            if result.full_url == target and result.get_method() == "POST":
                self.allowed = False
            return result
        with patch("ratelette.pilot_runner.urllib.request.Request", side_effect=constructed):
            self.attempt()
        self.assertEqual(self.phase(), "unknown")
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_during_final_journal_read_opens_no_http(self):
        original = self.f.journal.inspect
        unresolved_reads = 0
        def inspected(handle):
            nonlocal unresolved_reads
            saved = original(handle)
            if saved["phase"] == "dispatch-unresolved":
                unresolved_reads += 1
                self.allowed = False
            return saved
        with patch.object(self.f.journal, "inspect", side_effect=inspected):
            self.attempt()
        self.assertGreater(unresolved_reads, 0)
        self.assertEqual(self.phase(), "unknown")
        self.assertEqual(self.native.count(), 0)
        self.assert_consumed_no_replay()

    def test_revoke_after_http_keeps_receipt_but_stops_automatic_readback(self):
        with patch.object(self.native.endpoint, "open", side_effect=self.revoke_after(self.native.endpoint.open)):
            result = self.handler()(self.native.payload)
        self.assertEqual(self.native.count(), 1)
        self.assertEqual(self.phase(), "accepted-unverified")
        self.assertEqual(result.sequence.status, "after-evidence-unresolved")
        self.assertEqual(list(self.f.archive.root.glob("archive_*.json")), [])
        self.assert_consumed_no_replay()

    def test_revoke_during_after_marker_stops_collection_and_retains_attempt(self):
        collections = []
        original = self.f.collector.collect
        def collected(**kwargs):
            collections.append(kwargs["phase"])
            return original(**kwargs)
        with patch.object(self.f.collector, "collect", side_effect=collected), patch.object(
                self.f.archive, "reserve_after_collection_attempt", side_effect=self.revoke_after(
                    self.f.archive.reserve_after_collection_attempt)):
            result = self.handler()(self.native.payload)
        self.assertEqual(self.native.count(), 1)
        self.assertNotIn("after", collections)
        self.assertEqual(result.sequence.status, "after-evidence-unresolved")
        evidence, attempted = self.f.archive.read_after_attempt_state(
            journal=self.f.journal, execution=result.handle)
        self.assertIsNone(evidence)
        self.assertTrue(attempted)
        self.assert_consumed_no_replay()

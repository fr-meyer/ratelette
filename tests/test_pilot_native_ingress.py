"""Native DTO boundary and real-process recovery with fake providers only."""
import json
import multiprocessing
import os
import socket
import unittest
from pathlib import Path
from unittest.mock import patch

import test_pilot_runner as runner_fixture
import test_pilot_collection as collection_fixture
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_live_approval import PilotLiveApprovalStore
from ratelette.pilot_native_ingress import (
    PilotNativeIngressError, bind_native_pilot_handler, normalize_native_pilot_message,
)


class PilotNativeIngressTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runner_fixture.PilotRunnerTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.payload = dict(
            schema_version="ratelette.native_whatsapp_approval/v1",
            message_id=f.message.message_id, account_id=f.route.account_id,
            agent_id=f.route.agent_id, sender_e164=f.route.sender_e164,
            receiver_e164=f.route.receiver_e164, chat_sender_e164=f.route.sender_e164,
            chat_kind="direct", from_me=False, forwarded=False,
            sent_at_ms=int(f.message.sent_at.timestamp()*1000),
            received_at_ms=int(f.message.received_at.timestamp()*1000),
            text=f.message.text, singleton=True, plain_text=True,
        )
        self.log = f.approvals.root.parent / "fake-post-count"
        log = self.log
        class FakeEndpoint:
            def open(self, request, timeout):
                # O_APPEND records real process entries without retaining body,
                # private headers or provider data. Never opens a socket.
                fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.write(fd, b"POST\n")
                    os.fsync(fd)
                finally:
                    os.close(fd)
                return collection_fixture.Response(b"", request.full_url, status=200)
        self.endpoint = FakeEndpoint()
        f.write_factory_mock.return_value = self.endpoint
        self.dns = patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden"))
        self.dns.start(); self.addCleanup(self.dns.stop)
        # Only the isolated fixture under fake providers can exercise the runtime.
        runtime = patch("ratelette.pilot_native_ingress.NATIVE_PILOT_RUNTIME_ENABLED", True)
        runtime.start()
        self.addCleanup(runtime.stop)

    def handler(self, *, enabled=True, reopen=False):
        f = self.fixture
        return bind_native_pilot_handler(
            route=f.route, runtime_enabled=enabled, packet=f.packet, package=f.package,
            current_native_authority=lambda: True,
            reason="synthetic bounds",
            approvals=PilotLiveApprovalStore(f.approvals.root) if reopen else f.approvals,
            journal=PilotExecutionJournal(f.journal.root) if reopen else f.journal,
            archive=PilotEvidenceArchive(f.archive.root) if reopen else f.archive,
            collector=f.collector, safety=f.private.safety, evidence=f.private.evidence,
            credentials=f.collector.credentials, transport=f.transport,
        )

    def count(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def assert_rejected_without_effect(self, payload):
        f = self.fixture
        before_reads = len(f.read_opener.calls)
        with self.assertRaises((PilotNativeIngressError, ValueError)):
            self.handler()(payload)
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(f.read_opener.calls), before_reads)
        self.assertEqual(list(f.approvals.root.glob("approval_*.json")), [])

    def test_01_native_dto_snapshot_and_exact_packet_reach_fake_endpoint(self):
        normalized = normalize_native_pilot_message(self.payload, self.fixture.route)
        self.payload["text"] = "changed after normalization"
        self.assertEqual(normalized.text, self.fixture.message.text)
        self.payload["text"] = normalized.text
        result = self.handler()(self.payload)
        self.assertEqual(self.count(), 1)
        self.assertTrue(result.manual_review_required)
        self.assertFalse(result.live_pilot_complete)

    def test_02_route_and_receiver_changes_refuse_before_reads(self):
        for key, value in (("account_id", "other"), ("agent_id", "other"),
                           ("sender_e164", "+12025550110"), ("receiver_e164", "me"),
                           ("chat_sender_e164", "+12025550110"), ("chat_kind", "group")):
            with self.subTest(key=key):
                self.assert_rejected_without_effect({**self.payload, key:value})

    def test_03_unknown_or_forwarded_or_from_me_refuse_before_reads(self):
        for key in ("from_me", "forwarded"):
            for value in (True, None, 0, "false"):
                with self.subTest(key=key, value=value):
                    self.assert_rejected_without_effect({**self.payload, key:value})

    def test_04_batch_quote_media_and_nonexact_text_refuse(self):
        for changed in ({"singleton":False}, {"plain_text":False},
                        {"text":self.payload["text"]+"\n"},
                        {"text":self.payload["text"]+"\u200b"},
                        {"message_id":""}, {"quote":{}}, {"media":{}},
                        {"runtime_enabled":True}):
            with self.subTest(changed=changed):
                self.assert_rejected_without_effect({**self.payload, **changed})

    def test_05_stale_durable_receipt_and_delayed_delivery_refuse(self):
        f = self.fixture
        self.assert_rejected_without_effect({**self.payload,
            "received_at_ms":int((f.start.timestamp()-1)*1000)})
        f.clock_mock.return_value = f.end
        self.assert_rejected_without_effect(self.payload)

    def test_06_disabled_operator_config_cannot_be_enabled_by_message(self):
        with self.assertRaisesRegex(ValueError, "pilot-runner-disabled"):
            self.handler(enabled=False)(self.payload)
        self.assert_rejected_without_effect({**self.payload,"runtime_enabled":True})
        self.assertEqual(self.count(), 0)

    def test_07_two_real_workers_share_roots_and_dispatch_at_most_once(self):
        ctx = multiprocessing.get_context("fork")
        event = ctx.Event()
        def worker():
            event.wait(10)
            try:
                self.handler(reopen=True)(self.payload)
            except ValueError:
                pass
        workers = [ctx.Process(target=worker) for _ in range(2)]
        for worker_process in workers: worker_process.start()
        event.set()
        for worker_process in workers:
            worker_process.join(15)
            if worker_process.is_alive():
                worker_process.kill(); worker_process.join()
                self.fail("fixture worker exceeded bound")
            self.assertEqual(worker_process.exitcode, 0)
        # The final approval-record recheck is nonblocking too: another
        # worker can legitimately make the consumed attempt stop before HTTP.
        # Uncontended liveness is covered by case01; here enforce the shared
        # one-use contract and retained refusal, rather than requiring a send.
        attempts = self.count()
        self.assertLessEqual(attempts, 1)
        self.assertEqual(len(list(self.fixture.approvals.root.glob("approval_*.json"))), 1)
        with self.assertRaises(ValueError): self.handler(reopen=True)(self.payload)
        self.assertEqual(self.count(), attempts)

    def test_08_crash_at_each_durable_boundary_blocks_reopened_dispatch(self):
        f = self.fixture
        ctx = multiprocessing.get_context("fork")
        boundaries = [
            ("consume", f.approvals, "consume", False),
            ("before-retention", f.approvals, "retain_before", True),
            ("retained-before", f.approvals, "retain_before", False),
            ("reservation", f.journal, "reserve", False),
            ("binding", f.approvals, "bind_execution", False),
            ("dispatch-marker", f.journal, "start_dispatch", False),
            ("fake-send", self.endpoint, "open", False),
            ("receipt", f.journal, "record_receipt", False),
            ("archive", f.archive, "store_after", False),
        ]
        base = f.approvals.root.parent
        for label, obj, method, before in boundaries:
            with self.subTest(boundary=label):
                # Fresh physical roots for each crash cell; all objects are
                # created by the storage owner, never reset a consumed root.
                f.approvals = PilotLiveApprovalStore(base / (label+"-approvals"))
                f.journal = PilotExecutionJournal(base / (label+"-journal"))
                f.archive = PilotEvidenceArchive(base / (label+"-archive"))
                obj = (f.approvals if method in ("consume","retain_before","bind_execution")
                       else f.journal if method in ("reserve","start_dispatch","record_receipt")
                       else f.archive if method == "store_after" else self.endpoint)
                previous = self.count()
                original = getattr(obj, method)
                def crash(*args, **kwargs):
                    if before: os._exit(91)
                    original(*args, **kwargs)
                    os._exit(91)
                def child():
                    with patch.object(obj, method, side_effect=crash):
                        self.handler()(self.payload)
                worker_process = ctx.Process(target=child)
                worker_process.start(); worker_process.join(15)
                if worker_process.is_alive():
                    worker_process.kill(); worker_process.join()
                    self.fail("crash cell exceeded bound")
                self.assertEqual(worker_process.exitcode, 91)
                at_crash = self.count()
                self.assertLessEqual(at_crash - previous, 1)
                with self.assertRaises(ValueError):
                    self.handler(reopen=True)(self.payload)
                self.assertEqual(self.count(), at_crash)
                self.assertEqual(len(list(f.approvals.root.glob("approval_*.json"))), 1)

    def test_09_collection_expiry_retains_before_and_never_reserves(self):
        f = self.fixture
        original = f.collector.collect
        def expire(**kwargs):
            result = original(**kwargs)
            f.clock_mock.return_value = f.end
            return result
        with patch.object(f.collector, "collect", side_effect=expire):
            with self.assertRaises(ValueError): self.handler()(self.payload)
        files = list(f.approvals.root.glob("before_*.json"))
        self.assertEqual(len(files), 1)
        saved = files[0].read_bytes()
        with self.assertRaises(ValueError): self.handler(reopen=True)(self.payload)
        self.assertEqual(files[0].read_bytes(), saved)
        self.assertEqual(list(f.journal.root.glob("execution_*.json")), [])
        self.assertEqual(self.count(), 0)

    def test_10_unsealed_receipt_remains_manual_without_after_reads_or_replay(self):
        f = self.fixture
        with patch.object(f.journal,"record_receipt",side_effect=OSError("synthetic failure")):
            result = self.handler()(self.payload)
        self.assertEqual(f.journal.inspect(result.handle)["phase"], "dispatch-unresolved")
        self.assertTrue(result.manual_review_required)
        self.assertEqual(self.count(), 1)
        self.assertEqual(list(f.archive.root.glob("archive_*.json")), [])
        with self.assertRaises(ValueError): self.handler(reopen=True)(self.payload)
        self.assertEqual(self.count(), 1)

    def test_11_root_mode_or_alias_tampering_refuses_preserving_records(self):
        f = self.fixture
        f.approvals.root.chmod(0o755)
        try:
            with self.assertRaises(ValueError): self.handler()(self.payload)
        finally:
            f.approvals.root.chmod(0o700)
        self.assertEqual(self.count(), 0)
        parent = f.approvals.root.parent
        alias = parent / "approval-alias"
        alias.symlink_to(f.approvals.root, target_is_directory=True)
        with self.assertRaises(ValueError): PilotLiveApprovalStore(alias)
        self.assertEqual(list(f.approvals.root.glob("approval_*.json")), [])

    def test_12_network_and_dns_denial_are_active(self):
        with socket.socket() as sock:
            with self.assertRaises(AssertionError): sock.connect(("127.0.0.1",9))
        with self.assertRaises(AssertionError): socket.getaddrinfo("provider.invalid",443)
        self.handler()(self.payload)
        self.assertEqual(self.count(), 1)

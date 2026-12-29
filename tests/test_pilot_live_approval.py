"""Synthetic direct ingress, private storage and replay checks; no network."""
import copy
import os
import tempfile
import unittest
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import test_pilot_decision_packet as fixtures
from ratelette.pilot_journal import _canonical, _digest
from ratelette.approval_ledger import approval_entry_from_plan
from ratelette.pilot_live_approval import (
    PilotInboundWhatsAppMessage, PilotLiveApprovalError, PilotLiveApprovalStore,
    PilotWhatsAppRoute, check_pilot_decision_binding, pilot_live_approval_command,
    render_pilot_live_approval_request,
)


class PilotLiveApprovalTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PilotDecisionPacketTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.package = self.fixture.args["package"]
        self.packet = self.fixture.prepare()
        args = self.fixture.args
        self.route = PilotWhatsAppRoute(args["bot_account_id"], args["agent_id"],
                                       args["owner_sender_e164"], args["bot_receiver_e164"])
        self.now = args["window_start"] + timedelta(seconds=30)
        self.message = PilotInboundWhatsAppMessage(
            message_id="SYNTHETICMESSAGE01", account_id=self.route.account_id,
            agent_id=self.route.agent_id, sender_e164=self.route.sender_e164,
            receiver_e164=self.route.receiver_e164, chat_sender_e164=self.route.sender_e164,
            chat_kind="direct", from_me=False, forwarded=False,
            sent_at=args["window_start"] + timedelta(seconds=5),
            received_at=args["window_start"] + timedelta(seconds=10),
            text=pilot_live_approval_command(self.packet))
        self.clock = patch("ratelette.pilot_live_approval._utc_now", return_value=self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "approvals"
        self.store = PilotLiveApprovalStore(self.root)
        self.network = patch("socket.socket.connect", side_effect=AssertionError("network forbidden"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def consume(self, **changed):
        args = dict(packet=self.packet, package=self.package, reason="synthetic bounds",
                    route=self.route, message=self.message)
        args.update(changed)
        return self.store.consume(**args)

    def test_exact_direct_decision_is_durable_and_has_no_provider_effect(self):
        calls = len(self.fixture.fixture.fixture.opener.calls)
        approval = self.consume()
        saved = self.store.assert_consumed(approval)
        self.assertEqual(saved["packet_hash"], self.packet.packet_hash)
        self.assertEqual(saved["request_hash"], self.packet.request_hash)
        self.assertEqual(saved["stay_date"], "2026-11-21")
        self.assertEqual(saved["route"], self.route.as_dict())
        self.assertEqual(saved["kind"], "consumed-one-attempt")
        self.assertEqual(len(self.fixture.fixture.fixture.opener.calls), calls)
        self.assertEqual((self.root / ("approval_" + approval.message_key + ".json")).stat().st_mode & 0o777, 0o600)
        saved["packet_hash"] = "0" * 64
        self.assertEqual(self.store.assert_consumed(approval)["packet_hash"], self.packet.packet_hash)

    def test_storage_entry_delay_past_window_never_consumes(self):
        original = self.store._storage._locked
        with patch("ratelette.pilot_live_approval._utc_now", return_value=self.now) as clock:
            @contextmanager
            def delayed_entry():
                with original() as root_fd:
                    clock.return_value = self.fixture.args["window_end"]
                    yield root_fd
            with patch.object(self.store._storage, "_locked", new=delayed_entry):
                with self.assertRaises(PilotLiveApprovalError):
                    self.consume()
        self.assertEqual(list(self.root.glob("approval_*.json")), [])

    def test_record_scan_delay_past_window_never_consumes(self):
        original = os.listdir
        with patch("ratelette.pilot_live_approval._utc_now", return_value=self.now) as clock:
            def delayed_scan(fd):
                names = original(fd)
                clock.return_value = self.fixture.args["window_end"]
                return names
            with patch("ratelette.pilot_live_approval.os.listdir", side_effect=delayed_scan):
                with self.assertRaises(PilotLiveApprovalError):
                    self.consume()
        self.assertEqual(list(self.root.glob("approval_*.json")), [])

    def test_real_lock_contention_fails_without_waiting_or_consumption(self):
        with self.store._storage._locked():
            with self.assertRaises(PilotLiveApprovalError):
                self.consume()
        self.assertEqual(list(self.root.glob("approval_*.json")), [])

    def test_exact_review_request_is_ready_before_window_without_consumption(self):
        calls = len(self.fixture.fixture.fixture.opener.calls)
        with patch("ratelette.pilot_live_approval._utc_now", return_value=self.fixture.now):
            request = render_pilot_live_approval_request(packet=self.packet, package=self.package,
                                                       reason="synthetic bounds", route=self.route)
        self.assertIn(pilot_live_approval_command(self.packet), request)
        for value in (self.packet.packet_hash, self.packet.plan_hash, self.packet.entry_hash,
                      self.packet.request_hash, "2026-11-21", "minimum 130 / maximum 305"):
            self.assertIn(value, request)
        for private_value in (self.route.sender_e164, self.route.receiver_e164, "private/after.json"):
            self.assertNotIn(private_value, request)
        self.assertEqual(list(self.root.glob("approval_*.json")), [])
        self.assertEqual(len(self.fixture.fixture.fixture.opener.calls), calls)

    def test_wrong_or_unsafe_transport_metadata_blocks_before_consumption(self):
        for changed in (
            {"account_id": "wrong"}, {"agent_id": "wrong"},
            {"sender_e164": "+12025550114"}, {"receiver_e164": "+12025550110"},
            {"chat_sender_e164": "+12025550114"}, {"chat_kind": "group"},
            {"chat_kind": "self"}, {"from_me": True}, {"forwarded": True},
            {"from_me": 0}, {"forwarded": None}, {"message_id": ""},
            {"message_id": "../PRIVATE_DETAIL"}, {"message_id": "x" * 257},
            {"sent_at": self.now + timedelta(seconds=1)},
            {"received_at": self.now + timedelta(seconds=1)},
            {"sent_at": self.fixture.args["window_start"] - timedelta(seconds=1)},
            {"sent_at": self.now.replace(tzinfo=None)},
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(
                    PilotLiveApprovalError, "^approval-message-blocked$"):
                self.consume(message=replace(self.message, **changed))
        self.assertEqual(list(self.root.glob("approval_*.json")), [])

    def test_generic_or_changed_hash_date_execution_text_cannot_approve(self):
        for text in ("approved", "continue", self.message.text.lower(),
                     self.message.text + " retry", " " + self.message.text,
                     self.message.text.replace(self.packet.packet_hash, "0" * 64),
                     self.message.text.replace("2026-11-21", "2026-11-22"),
                     self.message.text.replace(self.packet.execution_id, "other")):
            with self.subTest(text=text), self.assertRaises(PilotLiveApprovalError):
                self.consume(message=replace(self.message, text=text))

    def test_packet_package_route_and_authority_tampering_fail_closed(self):
        for edit in (
            lambda d: d["scope"].update(stay_date="2026-11-22"),
            lambda d: d["scope"].update(listing_id="other"),
            lambda d: d["scope"].update(pms="other"),
            lambda d: d["scope"].update(property_id="42"),
            lambda d: d["scope"].update(currency="USD"),
            lambda d: d["request"].update(path="/elsewhere"),
            lambda d: d["request"]["body"]["overrides"][0].update(min_price=1),
            lambda d: d.update(writes_enabled=True),
            lambda d: d.update(extra=True),
        ):
            data = copy.deepcopy(self.packet.as_dict())
            edit(data)
            packet = replace(self.packet, _data=_canonical(data), packet_hash=_digest(data))
            with self.subTest(data=data), self.assertRaises(PilotLiveApprovalError):
                self.consume(packet=packet, message=replace(self.message, text=pilot_live_approval_command(packet)))
        with self.assertRaises(PilotLiveApprovalError):
            self.consume(package=replace(self.package, entry_hash="0" * 64))
        with self.assertRaises(PilotLiveApprovalError):
            self.consume(route=replace(self.route, sender_e164="+12025550114"))
        with self.assertRaises(PilotLiveApprovalError):
            self.consume(packet=replace(self.packet, source_authentication_proven=True))

    def test_closed_window_and_caller_clock_cannot_admit_decision(self):
        for now in (self.fixture.args["window_start"] - timedelta(seconds=1),
                    self.fixture.args["window_end"], self.fixture.args["window_end"] + timedelta(seconds=1)):
            with patch("ratelette.pilot_live_approval._utc_now", return_value=now), self.assertRaises(PilotLiveApprovalError):
                self.consume()
        with self.assertRaises(TypeError):
            self.consume(now=self.now)
        with self.assertRaises(TypeError):
            check_pilot_decision_binding(packet=self.packet, package=self.package,
                                        reason="synthetic bounds", route=self.route, now=self.now)

    def test_restart_and_new_message_cannot_reuse_consumed_packet(self):
        approval = self.consume()
        self.store = PilotLiveApprovalStore(self.root)
        self.assertEqual(self.store.assert_consumed(approval)["packet_hash"], self.packet.packet_hash)
        with self.assertRaisesRegex(PilotLiveApprovalError, "^approval-consumed-or-unresolved$"):
            self.consume()
        with self.assertRaises(PilotLiveApprovalError):
            self.consume(message=replace(self.message, message_id="ANOTHER01"))
        other = self.fixture.prepare(execution_id="another")
        with self.assertRaises(PilotLiveApprovalError):
            self.consume(packet=other, message=replace(self.message, message_id="ANOTHER02", text=pilot_live_approval_command(other)))

    def test_partial_write_is_retained_and_blocks_replay_after_restart(self):
        write = self.store._storage._write_new
        def fail_after_write(*args):
            write(*args)
            raise OSError("PRIVATE_STORAGE_DETAIL")
        with patch.object(self.store._storage, "_write_new", side_effect=fail_after_write):
            with self.assertRaisesRegex(PilotLiveApprovalError, "^approval-consumed-or-unresolved$") as caught:
                self.consume()
        self.assertNotIn("PRIVATE_STORAGE_DETAIL", str(caught.exception))
        self.store = PilotLiveApprovalStore(self.root)
        with self.assertRaises(PilotLiveApprovalError):
            self.consume()

    def test_one_message_id_cannot_approve_a_different_plan(self):
        self.consume()
        base = self.fixture.fixture
        plan = copy.deepcopy(base.plan)
        plan["id"] = "different-synthetic-plan"
        entry = approval_entry_from_plan(plan, approver=base.entry.approver,
                                        decision="approved", decided_at=base.entry.decided_at,
                                        evidence_refs=["synthetic/before"])
        package = base.make_package(plan=plan, entry=entry)
        packet = self.fixture.prepare(package=package, execution_id="different-execution")
        with self.assertRaisesRegex(PilotLiveApprovalError, "^approval-consumed-or-unresolved$"):
            self.consume(package=package, packet=packet,
                         message=replace(self.message, text=pilot_live_approval_command(packet)))

    def test_past_stay_is_rejected_even_inside_a_fresh_window(self):
        # Move both clocks and rebuild the packet so only the stay date is stale.
        shifted = self.fixture.now + timedelta(days=60)
        start = shifted + timedelta(minutes=1)
        with patch("ratelette.pilot_decision_packet._utc_now", return_value=shifted):
            packet = self.fixture.prepare(window_start=start, window_end=start + timedelta(minutes=4))
        with patch("ratelette.pilot_live_approval._utc_now", return_value=start), \
                self.assertRaisesRegex(PilotLiveApprovalError, "^approval-packet-blocked$"):
            check_pilot_decision_binding(packet=packet, package=self.package,
                                         reason="synthetic bounds", route=self.route)

    def test_missing_or_blank_allowed_date_never_consumes_an_exact_owner_message(self):
        key = "RATELETTE_PILOT_ALLOWED_STAY_DATE"
        for value in (None, "", " "):
            with self.subTest(value=value), patch.dict(os.environ):
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
                with self.assertRaises(PilotLiveApprovalError):
                    self.consume()
                self.assertEqual(list(self.root.glob("*.json")), [])

    def test_allowed_date_revoked_during_locked_record_scan_never_consumes(self):
        original = os.listdir
        key = "RATELETTE_PILOT_ALLOWED_STAY_DATE"

        def revoke_during_scan(fd):
            names = original(fd)
            os.environ.pop(key)
            return names

        with patch.dict(os.environ), patch(
            "ratelette.pilot_live_approval.os.listdir", side_effect=revoke_during_scan
        ) as scan:
            with self.assertRaisesRegex(PilotLiveApprovalError, "^approval-consumed-or-unresolved$"):
                self.consume()
            scan.assert_called_once()
            self.assertNotIn(key, os.environ)
        self.assertEqual(list(self.root.glob("*.json")), [])

    def test_closed_stay_remains_blocked_even_with_an_exact_owner_message(self):
        base = self.fixture.fixture
        batch = replace(base.batch, overrides=[replace(base.batch.overrides[0], date="2026-12-01")])
        plan = copy.deepcopy(base.plan)
        plan["changes"][0]["stay_date"] = "2026-12-01"
        plan["pilot_scope"]["exact_dates"] = ["2026-12-01"]
        plan["pilot_scope"]["request_hash"] = _digest({"method": "POST", "path": batch.path(), "body": batch.as_body()})
        entry = approval_entry_from_plan(plan, approver=base.entry.approver, decision="approved",
                                        decided_at=base.entry.decided_at, evidence_refs=["synthetic/before"])
        package = base.make_package(plan=plan, entry=entry)
        packet = self.fixture.prepare(package=package)
        with self.assertRaises(PilotLiveApprovalError):
            self.consume(package=package, packet=packet,
                         message=replace(self.message, text=pilot_live_approval_command(packet)))

    def test_corrupt_and_duplicate_key_records_block_without_overwrite(self):
        name = self.root / ("approval_" + "a" * 64 + ".json")
        for raw in (b'{', b'{"kind":"a","kind":"b"}'):
            name.write_bytes(raw)
            name.chmod(0o600)
            with self.assertRaises(PilotLiveApprovalError):
                self.consume()
            self.assertEqual(name.read_bytes(), raw)

    def test_two_store_instances_can_consume_only_once(self):
        other = PilotLiveApprovalStore(self.root)
        def attempt(store):
            try:
                store.consume(packet=self.packet, package=self.package, reason="synthetic bounds",
                              route=self.route, message=self.message)
                return True
            except PilotLiveApprovalError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, (self.store, other)))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(len(list(self.root.glob("approval_*.json"))), 1)


if __name__ == "__main__":
    unittest.main()

"""Synthetic review packet; it never reserves a journal or contacts a provider."""
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import test_pilot_before as fixtures
from ratelette.pilot_decision_packet import (
    PilotDecisionPacketError, prepare_pilot_decision_packet,
)
from ratelette.approval_ledger import plan_hash
from ratelette.pilot_journal import _digest


def freeze_decision_clock(test):
    # Keep the synthetic approval after the ledger entry and before the stay.
    current = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)
    clock = patch("ratelette.pilot_decision_packet._utc_now", return_value=current)
    clock.start()
    test.addCleanup(clock.stop)
    return current


class PilotDecisionPacketTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        allowed = patch.dict("os.environ", {"RATELETTE_PILOT_ALLOWED_STAY_DATE": "2026-11-21"})
        allowed.start()
        self.addCleanup(allowed.stop)
        self.fixture = fixtures.PilotBeforeTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.now = freeze_decision_clock(self)
        self.args = dict(
            package=self.fixture.package,
            reason="synthetic bounds",
            execution_id="pilot-review-1",
            owner_sender_e164="+12025550113",
            bot_receiver_e164="+12025550111",
            bot_account_id="main",
            agent_id="example-agent",
            window_start=self.now + timedelta(minutes=1),
            window_end=self.now + timedelta(minutes=5),
        )

    def prepare(self, **changed):
        return prepare_pilot_decision_packet(**{**self.args, **changed})

    def test_exact_packet_is_frozen_and_has_no_authority(self):
        calls = len(self.fixture.fixture.opener.calls)
        packet = self.prepare()
        data = packet.as_dict()
        self.assertEqual(data["decision"], "pending-separate-live-approval")
        self.assertEqual(data["scope"]["stay_date"], "2026-11-21")
        self.assertEqual(data["scope"]["property_id"], "987654")
        self.assertEqual(data["owner_approval_route"], {
            "channel": "whatsapp", "chat_kind": "direct",
            "account_id": "main", "agent_id": "example-agent",
            "sender_e164": "+12025550113",
            "receiver_e164": "+12025550111",
        })
        self.assertEqual(data["request_hash"],
                         self.fixture.plan["pilot_scope"]["request_hash"])
        self.assertEqual(data["request"]["body"], self.fixture.batch.as_body())
        self.assertEqual(packet.packet_hash, _digest(data))
        self.assertEqual(packet.plan_hash, self.fixture.package.plan_hash)
        self.assertEqual(packet.entry_hash, self.fixture.package.entry_hash)
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls)
        data["request"]["body"]["overrides"][0]["min_price"] = "1"
        self.assertEqual(packet.as_dict()["request_hash"],
                         self.fixture.plan["pilot_scope"]["request_hash"])
        self.assertNotEqual(packet.as_dict()["request"]["body"], data["request"]["body"])
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete",
                     "automation_ready"):
            self.assertIs(getattr(packet, flag), False)
            self.assertIs(packet.as_dict()[flag], False)

    def test_change_to_reason_or_execution_id_cannot_reuse_packet_hash(self):
        original = self.prepare()
        changed = self.prepare(execution_id="pilot-review-2")
        self.assertNotEqual(original.packet_hash, changed.packet_hash)
        changed_route = self.prepare(owner_sender_e164="+12025550114")
        self.assertNotEqual(original.packet_hash, changed_route.packet_hash)
        with self.assertRaisesRegex(PilotDecisionPacketError,
                                    "^pilot-decision-packet-blocked$"):
            self.prepare(reason="another reason")

    def test_unsafe_or_stale_operating_window_blocks(self):
        invalid = (
            {"execution_id": "../pilot"},
            {"execution_id": "x" * 97},
            {"owner_sender_e164": "821012345678"},
            {"owner_sender_e164": "+12025550111"},
            {"bot_account_id": "../main"},
            {"window_start": self.now - timedelta(seconds=1)},
            {"window_end": self.now + timedelta(minutes=12)},
            {"window_end": self.now + timedelta(minutes=1)},
            {"window_start": self.now + timedelta(days=2)},
            {"window_start": datetime(2026, 9, 29)},
        )
        for changed in invalid:
            with self.subTest(changed=changed), self.assertRaisesRegex(
                    PilotDecisionPacketError,
                    "^pilot-decision-packet-blocked$"):
                self.prepare(**changed)

    def test_caller_cannot_inject_clock_to_admit_distant_or_stale_window(self):
        for shifted in (self.now + timedelta(days=30),
                        self.now - timedelta(days=30)):
            with self.subTest(shifted=shifted), self.assertRaises(TypeError):
                self.prepare(
                    now=shifted,
                    window_start=shifted + timedelta(minutes=1),
                    window_end=shifted + timedelta(minutes=5),
                )
            with self.subTest(shifted=shifted), self.assertRaises(PilotDecisionPacketError):
                self.prepare(
                    window_start=shifted + timedelta(minutes=1),
                    window_end=shifted + timedelta(minutes=5),
                )

    def test_future_dated_plan_approval_blocks_review_packet(self):
        row = self.fixture.package.approval_entry().as_dict()
        row["decided_at"] = (self.now + timedelta(minutes=1)).isoformat()
        changed = replace(
            self.fixture.package,
            _entry_json=json.dumps(row).encode(),
            entry_hash=plan_hash(row),
        )
        with self.assertRaises(PilotDecisionPacketError):
            self.prepare(package=changed)

    def test_changed_package_reference_blocks(self):
        wrong = replace(self.fixture.package, plan_hash="0" * 64)
        with self.assertRaises(PilotDecisionPacketError):
            self.prepare(package=wrong)


if __name__ == "__main__":
    unittest.main()

"""Synthetic pilot journal reservation; no provider transport."""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import test_pilot_private_gate_inputs as support
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_reservation import (
    PilotReservationError, reserve_pilot_prepared_intent,
)
from ratelette.pricelabs_writer import PriceLabsLiveWriteGate


class PilotReservationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotPrivateGateInputsTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-reserve-")
        self.addCleanup(self.tmp.cleanup)
        self.journal = PilotExecutionJournal(Path(self.tmp.name) / "journal")
        package = self.fixture.fixture.fixture.package
        plan, entry = package.plan(), package.approval_entry()
        self.gate = PriceLabsLiveWriteGate(
            live_write_approved=True, approved_by=entry.approver,
            approval_reference="approval-ledger:" + package.plan_hash,
            approved_at=entry.decided_at, plan_id=plan["id"],
            plan_hash=package.plan_hash, execution_id="synthetic-pilot-1",
            after_snapshot_path=plan["pilot_scope"]["after_snapshot_path"],
            exact_dates=["2026-11-21"])

    def reserve(self, **changed):
        args = dict(
            package=self.fixture.fixture.fixture.package,
            reason="synthetic bounds",
            before=self.fixture.fixture.fixture.before,
            safety=self.fixture.safety, evidence=self.fixture.evidence,
            gate=self.gate, journal=self.journal)
        args.update(changed)
        return reserve_pilot_prepared_intent(**args)

    def test_exact_inputs_reserve_once_without_transport(self):
        opener = self.fixture.fixture.fixture.fixture.opener
        calls = len(opener.calls)
        result = self.reserve()
        saved = self.journal.inspect(result.handle)
        self.assertEqual(saved["phase"], "reserved")
        self.assertEqual(result.batch.as_body(),
                         self.fixture.fixture.fixture.batch.as_body())
        self.assertEqual(saved["intent"]["request"], {
            "method": "POST", "path": result.batch.path(),
            "body": result.batch.as_body(),
        })
        self.assertEqual(saved["intent"]["scope"],
                         self.fixture.fixture.fixture.package.plan()["pilot_scope"])
        self.assertTrue(result.gate_report.report()["live_apply_ready"])
        self.assertEqual(len(opener.calls), calls)
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete",
                     "automation_ready"):
            self.assertIs(getattr(result, flag), False)

    def test_wrong_gate_or_request_blocks_before_reservation(self):
        for changed in (
            {"gate": replace(self.gate, live_write_approved=False)},
            {"gate": replace(self.gate, approved_by="Other")},
            {"gate": replace(self.gate, after_snapshot_path="other/private.json")},
            {"gate": replace(self.gate, exact_dates=["2026-11-22"])},
            {"gate": replace(self.gate, execution_id="another", plan_hash="0" * 64)},
            {"reason": "different reason"},
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(
                PilotReservationError, "^reservation-input-blocked$"):
                self.reserve(**changed)
        self.assertFalse(any(
            p.name.startswith("execution_") for p in self.journal.root.iterdir()))

    def test_unbound_private_safety_blocks_before_reservation(self):
        with self.assertRaisesRegex(
            PilotReservationError, "^reservation-input-blocked$"):
            self.reserve(safety=replace(
                self.fixture.safety, bound_plan_hash="0" * 64))
        self.assertFalse(any(
            p.name.startswith("execution_") for p in self.journal.root.iterdir()))

    def test_stale_before_blocks_before_reservation(self):
        completed = datetime.fromisoformat(
            self.fixture.fixture.fixture.before.as_dict()[
                "collection_completed_at"])
        with self.assertRaisesRegex(
            PilotReservationError, "^reservation-input-blocked$"):
            self.reserve(now=completed + timedelta(minutes=11))
        self.assertFalse(any(
            p.name.startswith("execution_") for p in self.journal.root.iterdir()))

    def test_second_reservation_blocks_without_new_execution(self):
        first = self.reserve()
        with self.assertRaisesRegex(
            PilotReservationError, "^reservation-journal-unresolved$"):
            self.reserve(gate=replace(self.gate, execution_id="synthetic-pilot-2"))
        self.assertEqual(self.journal.inspect(first.handle)["phase"], "reserved")

    def test_partial_journal_failure_never_clears_consumed_plan(self):
        original = self.journal._write_new
        def fail_plan(root_fd, name, value):
            if name.startswith("plan_"):
                raise OSError("PRIVATE_DETAIL")
            return original(root_fd, name, value)
        with patch.object(self.journal, "_write_new", side_effect=fail_plan):
            with self.assertRaisesRegex(
                PilotReservationError, "^reservation-journal-unresolved$") as raised:
                self.reserve()
        self.assertNotIn("PRIVATE_DETAIL", str(raised.exception))
        self.assertTrue(any(
            p.name.startswith("execution_") for p in self.journal.root.iterdir()))
        with self.assertRaisesRegex(
            PilotReservationError, "^reservation-journal-unresolved$"):
            self.reserve(gate=replace(self.gate, execution_id="synthetic-pilot-2"))


if __name__ == "__main__":
    unittest.main()

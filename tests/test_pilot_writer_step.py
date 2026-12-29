"""Synthetic reserved writer step proof. No provider network request."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import test_live_writer_preflight as live_fixtures
import test_pilot_journal as journal_fixtures
from test_pilot_dispatch import ProbeTransport
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_gate_assembly import PreparedPilotGateReport
from ratelette.pilot_journal import PilotExecutionJournal, PilotJournalError
from ratelette.pilot_reservation import PilotReservedIntent
from ratelette.pilot_writer_step import (
    PilotWriterStepError, run_reserved_pilot_writer_step,
)
from ratelette.pricelabs_writer import PriceLabsOverrideWriter


class ReservedWriterStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-writer-step-")
        self.addCleanup(self.tmp.cleanup)
        values = journal_fixtures.package(execution_id="writer-step")
        self.batch, self.gate, self.plan = (
            values["batch"], values["gate"], values["approved_plan"])
        self.journal = PilotExecutionJournal(Path(self.tmp.name) / "journal")
        self.handle = self.journal.reserve(**values)
        self.probe = ProbeTransport(self.journal, self.handle)
        self.boundary = JournalBoundPriceLabsTransport(
            journal=self.journal, handle=self.handle, delegate=self.probe)
        fixture = live_fixtures.LiveWriterPreflightTests(methodName="runTest")
        fixture.setUp()
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        ns, pl = copy.deepcopy(fixture.nowistay), copy.deepcopy(fixture.pricelabs)
        for state in (ns, pl):
            state["listing_id"] = self.batch.listing_id
            state["observed_at"] = now
            state["items"][0]["listing_id"] = self.batch.listing_id
            state["items"][0]["stay_date"] = self.batch.dates()[0]
            state["items"][0]["observed_at"] = now
        pl["pms"] = self.batch.pms
        pl["items"][0]["pms"] = self.batch.pms

        class LiveOverrides:
            def overrides(inner, *, pms, listing_id):
                return [{"date": self.batch.dates()[0], "currency": "EUR",
                         "min_price": 130, "max_price": 305}]

        class CurrentState:
            def read_current_state(inner, *, pms, listing_id, exact_dates):
                return ns, pl

        report = {
            "schema_version": "ratelette.live_apply_gate/v1",
            "generated_at": now, "mode": "live-gate",
            "live_apply_ready": True, "writes_enabled": False,
            "provider_writes_enabled": False, "provider": "pricelabs",
            "pms": self.batch.pms, "blocking_codes": [],
            "scope": {"listing_id": self.batch.listing_id,
                      "dates": self.batch.dates()},
            "plan": {"id": self.plan["id"], "hash": self.gate.plan_hash},
            "approval": {"approved": True, "entry": {
                "plan_id": self.plan["id"], "plan_hash": self.gate.plan_hash,
                "approver": self.gate.approved_by, "decision": "approved",
                "decided_at": self.gate.approved_at.isoformat()}},
            "provider_preflight": {"ready": True, "blocking_codes": [],
                "scope": {"listing_id": self.batch.listing_id,
                          "pms": self.batch.pms, "dates": self.batch.dates()}},
            "after_snapshot": {"required": True,
                               "path": self.gate.after_snapshot_path},
        }
        self.report = report
        self.reserved = PilotReservedIntent(
            self.handle, self.batch,
            PreparedPilotGateReport(
                json.dumps(report).encode(), self.handle.plan_hash,
                "synthetic-collection"))
        self.writer = PriceLabsOverrideWriter(
            PriceLabsCredentials("synthetic-key"),
            transport=self.boundary, live_reader=LiveOverrides(),
            preflight_reader=CurrentState(), writes_enabled=True)

    def run_step(self, **changes):
        inputs = {
            "reserved": self.reserved, "journal": self.journal,
            "boundary": self.boundary, "writer": self.writer,
            "gate": self.gate, "approved_plan": self.plan,
        }
        inputs.update(changes)
        return run_reserved_pilot_writer_step(**inputs)

    def test_acceptance_requires_readback_and_never_returns_provider_body(self):
        result = self.run_step()
        self.assertEqual(result.phase, "accepted-unverified")
        self.assertEqual(result.http_status, 200)
        self.assertFalse(result.provider_verified)
        self.assertFalse(result.live_pilot_complete)
        self.assertFalse(result.automatic_retry_allowed)
        self.assertEqual(self.journal.inspect(self.handle)["phase"],
                         "accepted-unverified")
        self.assertEqual(self.probe.calls[0]["phase_at_send"],
                         "dispatch-unresolved")
        self.assertNotIn("private_provider_body", repr(result))

    def test_preflight_refusal_seals_no_send_across_restart(self):
        blocked = copy.deepcopy(self.report)
        blocked["live_apply_ready"] = False
        reserved = PilotReservedIntent(
            self.handle, self.batch,
            PreparedPilotGateReport(
                json.dumps(blocked).encode(), self.handle.plan_hash,
                "synthetic-collection"))
        with self.assertRaisesRegex(PilotWriterStepError, "^writer-not-sent$"):
            self.run_step(reserved=reserved)
        self.assertEqual(self.probe.calls, [])
        restarted = PilotExecutionJournal(self.journal.root)
        self.assertEqual(restarted.inspect(self.handle)["phase"], "not-sent")
        self.assertEqual(
            restarted.inspect(self.handle)["dispatch"]["kind"], "no-send-stop")
        with self.assertRaisesRegex(PilotWriterStepError,
                                    "^writer-step-input-blocked$"):
            self.run_step()

    def test_transport_uncertainty_is_never_relabeled_not_sent(self):
        self.probe.error = RuntimeError("PRIVATE_PROVIDER_ERROR")
        with self.assertRaisesRegex(PilotWriterStepError,
                                    "^writer-outcome-needs-review$") as raised:
            self.run_step()
        self.assertNotIn("PRIVATE", str(raised.exception))
        self.assertEqual(len(self.probe.calls), 1)
        self.assertEqual(self.journal.inspect(self.handle)["phase"], "unknown")
        self.assertEqual(
            self.journal.inspect(self.handle)["dispatch"]["kind"], "dispatch")

    def test_receipt_failure_after_send_remains_unresolved(self):
        with patch.object(self.journal, "record_receipt",
                          side_effect=PilotJournalError("PRIVATE_STORAGE")):
            with self.assertRaisesRegex(
                PilotWriterStepError, "^writer-outcome-needs-review$"):
                self.run_step()
        self.assertEqual(len(self.probe.calls), 1)
        restarted = PilotExecutionJournal(self.journal.root)
        self.assertEqual(restarted.inspect(self.handle)["phase"],
                         "dispatch-unresolved")

    def test_no_send_receipt_failure_still_blocks_restarted_send(self):
        blocked = copy.deepcopy(self.report)
        blocked["live_apply_ready"] = False
        reserved = PilotReservedIntent(
            self.handle, self.batch,
            PreparedPilotGateReport(
                json.dumps(blocked).encode(), self.handle.plan_hash,
                "synthetic-collection"))
        with patch.object(self.journal, "record_receipt",
                          side_effect=PilotJournalError("PRIVATE_STORAGE")):
            with self.assertRaisesRegex(
                PilotWriterStepError, "^writer-outcome-needs-review$"):
                self.run_step(reserved=reserved)
        self.assertEqual(self.probe.calls, [])
        restarted = PilotExecutionJournal(self.journal.root)
        self.assertEqual(restarted.inspect(self.handle)["phase"],
                         "no-send-unresolved")

    def test_post_send_inspection_failure_is_bounded_and_not_retried(self):
        original_inspect = self.journal.inspect

        def fail_after_accept(handle):
            saved = original_inspect(handle)
            if saved["phase"] == "accepted-unverified":
                raise PilotJournalError("PRIVATE_STORAGE")
            return saved

        with patch.object(self.journal, "inspect", side_effect=fail_after_accept):
            with self.assertRaisesRegex(
                PilotWriterStepError, "^writer-outcome-needs-review$") as raised:
                self.run_step()
        self.assertNotIn("PRIVATE", str(raised.exception))
        self.assertEqual(len(self.probe.calls), 1)
        self.assertEqual(original_inspect(self.handle)["phase"],
                         "accepted-unverified")

    def test_unexpected_post_send_inspection_error_is_bounded(self):
        original_inspect = self.journal.inspect

        def fail_after_accept(handle):
            saved = original_inspect(handle)
            if saved["phase"] == "accepted-unverified":
                raise OSError("PRIVATE_STORAGE_PATH")
            return saved

        with patch.object(self.journal, "inspect", side_effect=fail_after_accept):
            with self.assertRaisesRegex(
                PilotWriterStepError, "^writer-outcome-needs-review$") as raised:
                self.run_step()
        self.assertNotIn("PRIVATE", str(raised.exception))
        self.assertEqual(len(self.probe.calls), 1)
        self.assertEqual(original_inspect(self.handle)["phase"],
                         "accepted-unverified")

    def test_wrong_writer_boundary_never_reads_or_sends(self):
        other = JournalBoundPriceLabsTransport(
            journal=self.journal, handle=self.handle, delegate=self.probe)
        with self.assertRaisesRegex(
            PilotWriterStepError, "^writer-step-input-blocked$"):
            self.run_step(boundary=other)
        self.assertEqual(self.journal.inspect(self.handle)["phase"], "reserved")
        self.assertEqual(self.probe.calls, [])


if __name__ == "__main__":
    unittest.main()

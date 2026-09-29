"""Synthetic one-date sequence: one send, one readback, manual outcome."""
import copy
import json
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import test_live_writer_preflight as live_fixtures
import test_pilot_reservation as reservation_fixtures
from test_pilot_dispatch import ProbeTransport
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_sequence import (
    PilotSequenceError, run_reserved_pilot_sequence,
)
from ratelette.pricelabs_writer import PriceLabsOverrideWriter


class PilotSequenceTests(unittest.TestCase):
    def setUp(self):
        f = reservation_fixtures.PilotReservationTests(methodName="runTest")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.fixture = f
        self.reserved = f.reserve()
        self.package = f.fixture.fixture.fixture.package
        self.before = f.fixture.fixture.fixture.before
        self.collector = f.fixture.fixture.fixture.fixture.collector
        self.opener = f.fixture.fixture.fixture.fixture.opener
        self.archive = PilotEvidenceArchive(Path(f.tmp.name) / "archive")
        self.probe = ProbeTransport(f.journal, self.reserved.handle)
        self.boundary = JournalBoundPriceLabsTransport(
            journal=f.journal, handle=self.reserved.handle, delegate=self.probe)

        live = live_fixtures.LiveWriterPreflightTests(methodName="runTest")
        live.setUp()
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        ns, pl = copy.deepcopy(live.nowistay), copy.deepcopy(live.pricelabs)
        for state in (ns, pl):
            state["listing_id"] = self.reserved.batch.listing_id
            state["observed_at"] = stamp
            state["items"][0]["listing_id"] = self.reserved.batch.listing_id
            state["items"][0]["stay_date"] = self.reserved.batch.dates()[0]
            state["items"][0]["observed_at"] = stamp
        pl["pms"] = self.reserved.batch.pms
        pl["items"][0]["pms"] = self.reserved.batch.pms
        batch = self.reserved.batch

        class LiveOverrides:
            def overrides(inner, *, pms, listing_id):
                return [{"date": batch.dates()[0], "currency": "EUR",
                         "min_price": 130, "max_price": 305}]

        class CurrentState:
            def read_current_state(inner, *, pms, listing_id, exact_dates):
                return ns, pl

        self.writer = PriceLabsOverrideWriter(
            PriceLabsCredentials("synthetic-key"),
            transport=self.boundary, live_reader=LiveOverrides(),
            preflight_reader=CurrentState(), writes_enabled=True)

    def run_sequence(self, **changed):
        args = dict(
            package=self.package, reserved=self.reserved, before=self.before,
            journal=self.fixture.journal, boundary=self.boundary,
            writer=self.writer, gate=self.fixture.gate,
            collector=self.collector, archive=self.archive)
        args.update(changed)
        return run_reserved_pilot_sequence(**args)

    def test_accepted_send_has_one_readback_and_stays_manual(self):
        reads_before = len(self.opener.calls)
        result = self.run_sequence()
        self.assertEqual(result.status, "manual-review")
        self.assertEqual(result.journal_phase, "accepted-unverified")
        self.assertEqual(result.writer_outcome, "accepted-unverified")
        self.assertEqual(result.monitor_status, "evidence-blocked-manual-review")
        self.assertEqual(len(self.probe.calls), 1)
        self.assertEqual(self.probe.calls[0]["phase_at_send"],
                         "dispatch-unresolved")
        self.assertEqual(len(self.opener.calls), reads_before + 3)
        self.assertFalse(result.provider_verified)
        self.assertFalse(result.automatic_retry_allowed)
        self.assertFalse(result.live_pilot_complete)
        self.assertFalse(result.automation_ready)

    def test_preflight_refusal_is_archived_without_send(self):
        blocked = copy.deepcopy(self.reserved.gate_report.report())
        blocked["live_apply_ready"] = False
        report = replace(
            self.reserved.gate_report,
            _report_json=json.dumps(blocked).encode())
        result = self.run_sequence(reserved=replace(
            self.reserved, gate_report=report))
        self.assertEqual(result.status, "manual-review")
        self.assertEqual(result.journal_phase, "not-sent")
        self.assertEqual(result.writer_outcome, "writer-not-sent")
        self.assertEqual(result.monitor_status, "transport-not-accepted")
        self.assertEqual(self.probe.calls, [])
        self.assertFalse(result.automatic_retry_allowed)

    def test_receipt_failure_never_triggers_after_read_or_second_send(self):
        reads_before = len(self.opener.calls)
        with patch.object(self.fixture.journal, "record_receipt",
                          side_effect=OSError("PRIVATE_STORAGE_DETAIL")):
            result = self.run_sequence()
        self.assertEqual(result.status, "journal-unsealed")
        self.assertEqual(result.journal_phase, "dispatch-unresolved")
        self.assertEqual(result.writer_outcome, "writer-outcome-needs-review")
        self.assertEqual(len(self.probe.calls), 1)
        self.assertEqual(len(self.opener.calls), reads_before)
        self.assertFalse(result.automatic_retry_allowed)
        self.assertNotIn("PRIVATE", repr(result))

    def test_mismatched_before_binding_blocks_before_send(self):
        changed = replace(self.reserved.gate_report, collection_hash="0" * 64)
        with self.assertRaisesRegex(PilotSequenceError,
                                    "^sequence-input-blocked$"):
            self.run_sequence(reserved=replace(
                self.reserved, gate_report=changed))
        self.assertEqual(self.fixture.journal.inspect(
            self.reserved.handle)["phase"], "reserved")
        self.assertEqual(self.probe.calls, [])

    def test_after_collection_failure_is_durable_and_never_retries_send(self):
        with patch.object(self.collector, "collect",
                          side_effect=OSError("PRIVATE_PROVIDER_DETAIL")):
            result = self.run_sequence()
        self.assertEqual(result.status, "after-evidence-unresolved")
        self.assertEqual(result.journal_phase, "accepted-unverified")
        self.assertEqual(len(self.probe.calls), 1)
        self.assertNotIn("PRIVATE", repr(result))
        state = self.archive.read_after_attempt_state(
            journal=self.fixture.journal, execution=self.reserved.handle)
        self.assertEqual(state[0], None)
        self.assertTrue(state[1])
        self.assertFalse(result.automatic_retry_allowed)


if __name__ == "__main__":
    unittest.main()

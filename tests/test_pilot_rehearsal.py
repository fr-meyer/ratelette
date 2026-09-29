"""One-date cross-component rehearsal with synthetic providers only."""
import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import test_live_writer_preflight as live_fixtures
import test_pilot_binding as binding_fixtures
from test_pilot_dispatch import ProbeTransport
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_after import (
    assess_pilot_after_restart, collect_and_archive_pilot_after,
)
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport
from ratelette.pilot_downstream_collection import (
    PilotDownstreamCollectionError, collect_and_archive_pilot_downstream,
)
from ratelette.pilot_downstream_restart import assess_pilot_downstream_restart
from ratelette.pilot_gate_assembly import PreparedPilotGateReport
from ratelette.pilot_monitor import assess_pilot_monitor
from ratelette.pilot_reservation import PilotReservedIntent
from ratelette.pilot_writer_step import PilotWriterStepError, run_reserved_pilot_writer_step
from ratelette.pricelabs_writer import PriceLabsOverrideWriter


class PilotRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.fixture = binding_fixtures.PilotBindingTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.probe = ProbeTransport(f.journal, f.handle)
        self.boundary = JournalBoundPriceLabsTransport(
            journal=f.journal, handle=f.handle, delegate=self.probe)

        live = live_fixtures.LiveWriterPreflightTests(methodName="runTest")
        live.setUp()
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        ns, pl = copy.deepcopy(live.nowistay), copy.deepcopy(live.pricelabs)
        for state in (ns, pl):
            state["listing_id"] = f.batch.listing_id
            state["observed_at"] = stamp
            state["items"][0]["listing_id"] = f.batch.listing_id
            state["items"][0]["stay_date"] = f.batch.dates()[0]
            state["items"][0]["observed_at"] = stamp
        pl["pms"] = f.batch.pms
        pl["items"][0]["pms"] = f.batch.pms

        class LiveOverrides:
            def overrides(inner, *, pms, listing_id):
                return [{"date": f.batch.dates()[0], "currency": "EUR",
                         "min_price": 130, "max_price": 305}]

        class CurrentState:
            def read_current_state(inner, *, pms, listing_id, exact_dates):
                return ns, pl

        report = {
            "schema_version": "ratelette.live_apply_gate/v1",
            "generated_at": stamp, "mode": "live-gate",
            "live_apply_ready": True, "writes_enabled": False,
            "provider_writes_enabled": False, "provider": "pricelabs",
            "pms": f.batch.pms, "blocking_codes": [],
            "scope": {"listing_id": f.batch.listing_id, "dates": f.batch.dates()},
            "plan": {"id": f.plan["id"], "hash": f.gate.plan_hash},
            "approval": {"approved": True, "entry": {
                "plan_id": f.plan["id"], "plan_hash": f.gate.plan_hash,
                "approver": f.gate.approved_by, "decision": "approved",
                "decided_at": f.gate.approved_at.isoformat()}},
            "provider_preflight": {"ready": True, "blocking_codes": [],
                "scope": {"listing_id": f.batch.listing_id, "pms": f.batch.pms,
                          "dates": f.batch.dates()}},
            "after_snapshot": {"required": True,
                               "path": f.gate.after_snapshot_path},
        }
        self.report = report
        self.reserved = PilotReservedIntent(
            f.handle, f.batch,
            PreparedPilotGateReport(
                json.dumps(report).encode(), f.handle.plan_hash,
                f.before.record_hash))
        self.writer = PriceLabsOverrideWriter(
            PriceLabsCredentials("synthetic-key"),
            transport=self.boundary, live_reader=LiveOverrides(),
            preflight_reader=CurrentState(), writes_enabled=True)

    def write_once(self, *, reserved=None):
        f = self.fixture
        return run_reserved_pilot_writer_step(
            reserved=reserved or self.reserved, journal=f.journal,
            boundary=self.boundary, writer=self.writer,
            gate=f.gate, approved_plan=f.plan)

    def collect_after(self):
        f = self.fixture
        return collect_and_archive_pilot_after(
            collector=f.fixture.collector, archive=f.archive,
            journal=f.journal, handle=f.handle,
            approved_plan=f.plan, before=f.before)

    def test_synthetic_send_after_archive_monitor_remains_manual(self):
        f = self.fixture
        reads_before = len(f.fixture.opener.calls)
        writer_result = self.write_once()
        self.assertEqual(writer_result.phase, "accepted-unverified")
        self.assertEqual(self.probe.calls[0]["phase_at_send"],
                         "dispatch-unresolved")
        self.assertEqual(f.journal.inspect(f.handle)["phase"],
                         "accepted-unverified")
        after = self.collect_after()
        self.assertFalse(after.recovered_existing)
        self.assertEqual(len(f.fixture.opener.calls), reads_before + 3)
        packet = f.archive.inspect(journal=f.journal, handle=after.evidence_handle)
        self.assertEqual(packet["journal_records"]["phase"],
                         "accepted-unverified")
        self.assertEqual(packet["collection_records"]["before"]["record_hash"],
                         f.before.record_hash)
        assessment = assess_pilot_monitor(
            archive=f.archive, journal=f.journal, handle=f.handle)
        self.assertEqual(assessment.status, "evidence-blocked-manual-review")
        self.assertTrue(assessment.manual_review_required)
        self.assertFalse(assessment.automation_ready)
        self.assertFalse(assessment.live_pilot_complete)
        restarted = assess_pilot_after_restart(
            archive=f.archive, journal=f.journal, handle=f.handle)
        self.assertEqual(restarted.status, "archived-after-evidence")
        self.assertEqual(len(self.probe.calls), 1)
        self.assertEqual(len(f.fixture.opener.calls), reads_before + 3)

    def test_preflight_stop_is_archived_without_synthetic_send(self):
        f = self.fixture
        blocked = copy.deepcopy(self.report)
        blocked["live_apply_ready"] = False
        reserved = PilotReservedIntent(
            f.handle, f.batch,
            PreparedPilotGateReport(
                json.dumps(blocked).encode(), f.handle.plan_hash,
                f.before.record_hash))
        with self.assertRaisesRegex(PilotWriterStepError, "^writer-not-sent$"):
            self.write_once(reserved=reserved)
        self.assertEqual(self.probe.calls, [])
        self.assertEqual(f.journal.inspect(f.handle)["phase"], "not-sent")
        after = self.collect_after()
        packet = f.archive.inspect(journal=f.journal, handle=after.evidence_handle)
        self.assertEqual(packet["journal_records"]["phase"], "not-sent")
        assessment = assess_pilot_monitor(
            archive=f.archive, journal=f.journal, handle=f.handle)
        self.assertEqual(assessment.status, "transport-not-accepted")
        self.assertTrue(assessment.manual_review_required)
        self.assertFalse(assessment.automatic_retry_allowed)

    def test_accepted_attempt_rehearses_later_readback_without_second_send(self):
        f = self.fixture
        self.assertEqual(self.write_once().phase, "accepted-unverified")
        immediate = self.collect_after()
        self.assertFalse(immediate.recovered_existing)
        reads_before_downstream = len(f.fixture.opener.calls)
        started = datetime.now(timezone.utc)
        original = f.fixture.collector.collect
        reads = []

        def read_with_marker(*, stay_date, phase):
            state = assess_pilot_downstream_restart(
                archive=f.archive, journal=f.journal, execution=f.handle)
            self.assertEqual(state.status, "attempt-unresolved")
            reads.append((stay_date, phase))
            return original(stay_date=stay_date, phase=phase)

        with patch.object(f.fixture.collector, "collect",
                          side_effect=read_with_marker):
            downstream = collect_and_archive_pilot_downstream(
                archive=f.archive, journal=f.journal, execution=f.handle,
                collector=f.fixture.collector, window_start=started,
                window_end=started + timedelta(minutes=5))
        self.assertEqual(reads, [(f.batch.dates()[0], "after")] * 2)
        self.assertEqual(len(f.fixture.opener.calls), reads_before_downstream + 6)
        self.assertEqual(len(self.probe.calls), 1)
        restart = assess_pilot_downstream_restart(
            archive=f.archive, journal=f.journal, execution=f.handle)
        self.assertEqual(restart.status, "archived-downstream-evidence")
        self.assertEqual(downstream.evidence_handle, restart.evidence_handle)
        self.assertTrue(downstream.manual_review_required)
        for key in ("writes_enabled", "provider_writes_enabled",
                    "source_authentication_proven", "automatic_retry_allowed",
                    "rollback_authorized", "live_pilot_complete",
                    "automation_ready", "changed_price_propagation_proven"):
            self.assertIs(getattr(downstream, key), False)
        with patch.object(f.fixture.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-consumed$",
            ):
                collect_and_archive_pilot_downstream(
                    archive=f.archive, journal=f.journal, execution=f.handle,
                    collector=f.fixture.collector, window_start=started,
                    window_end=started + timedelta(minutes=5))
        self.assertEqual(len(self.probe.calls), 1)

    def test_not_sent_rehearsal_never_starts_downstream_reads(self):
        f = self.fixture
        blocked = copy.deepcopy(self.report)
        blocked["live_apply_ready"] = False
        reserved = PilotReservedIntent(
            f.handle, f.batch,
            PreparedPilotGateReport(
                json.dumps(blocked).encode(), f.handle.plan_hash,
                f.before.record_hash))
        with self.assertRaisesRegex(PilotWriterStepError, "^writer-not-sent$"):
            self.write_once(reserved=reserved)
        self.collect_after()
        started = datetime.now(timezone.utc)
        with patch.object(f.fixture.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-source-blocked$",
            ):
                collect_and_archive_pilot_downstream(
                    archive=f.archive, journal=f.journal, execution=f.handle,
                    collector=f.fixture.collector, window_start=started,
                    window_end=started + timedelta(minutes=5))
        self.assertEqual(self.probe.calls, [])
        marker = f.archive.root / (
            "downstream_attempt_" + f.handle.execution_id + ".json")
        self.assertFalse(marker.exists())




if __name__ == "__main__":
    unittest.main()

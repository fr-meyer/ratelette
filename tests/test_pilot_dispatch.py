"""Synthetic dispatch-boundary proof. No provider or network call."""
import copy
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import test_live_writer_preflight as live_fixtures
import test_pilot_journal as journal_fixtures
from ratelette.pilot_dispatch import JournalBoundPriceLabsTransport, PilotDispatchError
from ratelette.pilot_journal import PilotExecutionJournal, PilotJournalError
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pricelabs_writer import PriceLabsOverrideWriter, PriceLabsWriteDisabled


class ProbeTransport:
    def __init__(self, journal, handle, *, status=200, error=None):
        self.journal, self.handle = journal, handle
        self.status, self.error = status, error
        self.calls = []

    def request(self, method, path, *, body, headers, timeout):
        self.calls.append({
            "phase_at_send": self.journal.inspect(self.handle)["phase"],
            "method": method, "path": path, "body": body,
        })
        if self.error is not None:
            raise self.error
        return self.status, {"private_provider_body": "DO_NOT_RETAIN"}


class PilotDispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-pilot-dispatch-")
        self.addCleanup(self.tmp.cleanup)
        self.counter = 0

    def setup_execution(self, *, status=200, error=None):
        self.counter += 1
        journal = PilotExecutionJournal(Path(self.tmp.name) / ("journal-" + str(self.counter)))
        values = journal_fixtures.package(execution_id="dispatch-" + str(self.counter))
        handle = journal.reserve(**values)
        probe = ProbeTransport(journal, handle, status=status, error=error)
        boundary = JournalBoundPriceLabsTransport(
            journal=journal, handle=handle, delegate=probe)
        request = journal.inspect(handle)["intent"]["request"]
        args = (request["method"], request["path"])
        kwargs = {"body": request["body"], "headers": {"X-API-Key": "synthetic-key"},
                  "timeout": 1.0}
        return journal, handle, probe, boundary, args, kwargs

    def test_marker_is_durable_before_synthetic_send_and_body_is_discarded(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        self.assertEqual(boundary.request(*args, **kwargs), (200, None))
        self.assertEqual([call["phase_at_send"] for call in probe.calls],
                         ["dispatch-unresolved"])
        self.assertEqual(journal.inspect(handle)["phase"], "accepted-unverified")
        self.assertEqual(journal.inspect(handle)["receipt"]["http_status"], 200)
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.request(*args, **kwargs)
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.mark_not_sent()
        self.assertEqual(journal.inspect(handle)["phase"], "accepted-unverified")
        self.assertEqual(len(probe.calls), 1)

    def test_wrong_request_never_dispatches_and_can_be_sealed_not_sent(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        wrong = dict(kwargs)
        wrong["body"] = {"overrides": []}
        with self.assertRaisesRegex(PilotDispatchError, "^request-intent-mismatch$"):
            boundary.request(*args, **wrong)
        self.assertEqual(probe.calls, [])
        self.assertEqual(journal.inspect(handle)["phase"], "reserved")
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.mark_not_sent()
        journal.record_receipt(handle, outcome="not-sent")
        self.assertEqual(journal.inspect(handle)["phase"], "not-sent")
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.request(*args, **kwargs)

    def test_writer_preflight_refusal_is_sealed_not_sent_without_transport(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        values = journal_fixtures.package(execution_id=handle.execution_id)
        batch, gate, plan = (
            values["batch"], values["gate"], values["approved_plan"])

        class LiveOverrides:
            def overrides(self, *, pms, listing_id):
                return [{"date": batch.dates()[0], "currency": "EUR",
                         "min_price": 130, "max_price": 305}]

        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="synthetic-key"),
            transport=boundary, live_reader=LiveOverrides(), writes_enabled=True)
        with self.assertRaises(PriceLabsWriteDisabled):
            writer.clear_final_price_keep_minmax(
                batch, gate=gate, live_gate_report=None, approved_plan=plan)
        self.assertEqual(journal.inspect(handle)["phase"], "reserved")
        self.assertEqual(probe.calls, [])

        boundary.mark_not_sent()
        self.assertEqual(journal.inspect(handle)["phase"], "not-sent")
        self.assertEqual(journal.inspect(handle)["dispatch"]["kind"], "no-send-stop")
        self.assertIsNone(journal.inspect(handle)["receipt"]["http_status"])
        self.assertEqual(probe.calls, [])
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.request(*args, **kwargs)
        reopened = JournalBoundPriceLabsTransport(
            journal=PilotExecutionJournal(journal.root),
            handle=handle, delegate=probe)
        with self.assertRaisesRegex(PilotDispatchError, "^journal-not-reserved$"):
            reopened.request(*args, **kwargs)
        self.assertEqual(probe.calls, [])

    def test_inspection_failure_cannot_precede_durable_no_send_stop(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        with patch.object(journal, "inspect",
                          side_effect=PilotJournalError("PRIVATE_INSPECTION_DETAIL")):
            boundary.mark_not_sent()
        reopened = PilotExecutionJournal(journal.root)
        self.assertEqual(reopened.inspect(handle)["phase"], "not-sent")
        fresh_boundary = JournalBoundPriceLabsTransport(
            journal=reopened, handle=handle, delegate=probe)
        with self.assertRaisesRegex(PilotDispatchError, "^journal-not-reserved$"):
            fresh_boundary.request(*args, **kwargs)
        self.assertEqual(probe.calls, [])

    def test_not_sent_receipt_failure_has_safe_error_and_no_send(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        with patch.object(journal, "record_receipt",
                          side_effect=PilotJournalError("PRIVATE_STORAGE_DETAIL")):
            with self.assertRaisesRegex(
                PilotDispatchError, "^receipt-unresolved$") as raised:
                boundary.mark_not_sent()
        self.assertNotIn("PRIVATE", str(raised.exception))
        self.assertEqual(probe.calls, [])
        restarted_journal = PilotExecutionJournal(journal.root)
        self.assertEqual(
            restarted_journal.inspect(handle)["phase"], "no-send-unresolved")
        reopened = JournalBoundPriceLabsTransport(
            journal=restarted_journal, handle=handle, delegate=probe)
        with self.assertRaisesRegex(PilotDispatchError, "^journal-not-reserved$"):
            reopened.request(*args, **kwargs)
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.request(*args, **kwargs)
        self.assertEqual(probe.calls, [])

    def test_type_substitutions_never_match_sealed_request(self):
        for field, replacement in (("update_children", 0), ("min_price", 130.0)):
            with self.subTest(field=field):
                journal, handle, probe, boundary, args, kwargs = self.setup_execution()
                wrong = copy.deepcopy(kwargs)
                if field == "update_children":
                    self.assertIs(wrong["body"][field], False)
                    wrong["body"][field] = replacement
                else:
                    self.assertEqual(wrong["body"]["overrides"][0][field], 130)
                    wrong["body"]["overrides"][0][field] = replacement
                with self.assertRaisesRegex(PilotDispatchError, "^request-intent-mismatch$"):
                    boundary.request(*args, **wrong)
                self.assertEqual(probe.calls, [])
                self.assertEqual(journal.inspect(handle)["phase"], "reserved")

    def test_marker_failure_cannot_invoke_transport(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        with patch.object(journal, "start_dispatch",
                          side_effect=PilotJournalError("storage-error")):
            with self.assertRaisesRegex(PilotDispatchError, "^dispatch-marker-unresolved$"):
                boundary.request(*args, **kwargs)
        self.assertEqual(probe.calls, [])
        self.assertEqual(journal.inspect(handle)["phase"], "reserved")

    def test_transport_exception_seals_unknown_without_private_text_or_retry(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution(
            error=RuntimeError("PRIVATE_PROVIDER_RESPONSE"))
        with self.assertRaisesRegex(PilotDispatchError, "^transport-outcome-unknown$") as raised:
            boundary.request(*args, **kwargs)
        self.assertNotIn("PRIVATE_PROVIDER", str(raised.exception))
        self.assertEqual(probe.calls[0]["phase_at_send"], "dispatch-unresolved")
        self.assertEqual(journal.inspect(handle)["phase"], "unknown")
        self.assertIsNone(journal.inspect(handle)["receipt"]["http_status"])
        with self.assertRaisesRegex(PilotDispatchError, "^dispatch-already-attempted$"):
            boundary.request(*args, **kwargs)

    def test_status_classes_remain_distinct_and_nonaccepted_never_return(self):
        for status, phase, code in (
            (422, "rejected", "transport-rejected"),
            (409, "unknown", "transport-outcome-unknown"),
            (500, "unknown", "transport-outcome-unknown"),
            ("200", "unknown", "transport-outcome-unknown"),
        ):
            with self.subTest(status=status):
                journal, handle, probe, boundary, args, kwargs = self.setup_execution(status=status)
                with self.assertRaisesRegex(PilotDispatchError, "^" + code + "$"):
                    boundary.request(*args, **kwargs)
                self.assertEqual(journal.inspect(handle)["phase"], phase)
                self.assertEqual(len(probe.calls), 1)

    def test_real_writer_preflight_occurs_before_synthetic_dispatch(self):
        self.counter += 1
        values = journal_fixtures.package(execution_id="writer-dispatch")
        batch, gate, plan = values["batch"], values["gate"], values["approved_plan"]
        journal = PilotExecutionJournal(Path(self.tmp.name) / "writer-journal")
        handle = journal.reserve(**values)
        probe = ProbeTransport(journal, handle)
        boundary = JournalBoundPriceLabsTransport(
            journal=journal, handle=handle, delegate=probe)

        fixture = live_fixtures.LiveWriterPreflightTests(methodName="runTest")
        fixture.setUp()
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        ns, pl = copy.deepcopy(fixture.nowistay), copy.deepcopy(fixture.pricelabs)
        for state in (ns, pl):
            state["listing_id"] = batch.listing_id
            state["observed_at"] = now
            state["items"][0]["listing_id"] = batch.listing_id
            state["items"][0]["stay_date"] = batch.dates()[0]
            state["items"][0]["observed_at"] = now
        pl["pms"] = batch.pms
        pl["items"][0]["pms"] = batch.pms

        class LiveOverrides:
            def overrides(self, *, pms, listing_id):
                return [{"date": batch.dates()[0], "currency": "EUR",
                         "min_price": 130, "max_price": 305}]

        class CurrentState:
            def read_current_state(self, *, pms, listing_id, exact_dates):
                return ns, pl

        report = {
            "schema_version": "ratelette.live_apply_gate/v1",
            "generated_at": now, "mode": "live-gate",
            "live_apply_ready": True, "writes_enabled": False,
            "provider_writes_enabled": False, "provider": "pricelabs",
            "pms": batch.pms, "blocking_codes": [],
            "scope": {"listing_id": batch.listing_id, "dates": batch.dates()},
            "plan": {"id": plan["id"], "hash": gate.plan_hash},
            "approval": {"approved": True, "entry": {
                "plan_id": plan["id"], "plan_hash": gate.plan_hash,
                "approver": gate.approved_by, "decision": "approved",
                "decided_at": gate.approved_at.isoformat()}},
            "provider_preflight": {"ready": True, "blocking_codes": [],
                "scope": {"listing_id": batch.listing_id, "pms": batch.pms,
                          "dates": batch.dates()}},
            "after_snapshot": {"required": True, "path": gate.after_snapshot_path},
        }
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="synthetic-key"),
            transport=boundary, live_reader=LiveOverrides(),
            preflight_reader=CurrentState(), writes_enabled=True)
        blocked = copy.deepcopy(report)
        blocked["live_apply_ready"] = False
        with self.assertRaises(PriceLabsWriteDisabled):
            writer.clear_final_price_keep_minmax(
                batch, gate=gate, live_gate_report=blocked, approved_plan=plan)
        self.assertEqual(journal.inspect(handle)["phase"], "reserved")
        self.assertEqual(probe.calls, [])
        result = writer.clear_final_price_keep_minmax(
            batch, gate=gate, live_gate_report=report, approved_plan=plan)
        self.assertEqual(result.status_code, 200)
        self.assertIsNone(result.response)
        self.assertEqual(probe.calls[0]["phase_at_send"], "dispatch-unresolved")
        self.assertEqual(journal.inspect(handle)["phase"], "accepted-unverified")

    def test_receipt_storage_failure_after_send_remains_unresolved_on_restart(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution()
        with patch.object(journal, "record_receipt",
                          side_effect=PilotJournalError("storage-error")):
            with self.assertRaisesRegex(PilotDispatchError, "^receipt-unresolved$"):
                boundary.request(*args, **kwargs)
        self.assertEqual(len(probe.calls), 1)
        self.assertEqual(probe.calls[0]["phase_at_send"], "dispatch-unresolved")
        restarted_journal = PilotExecutionJournal(journal.root)
        self.assertEqual(restarted_journal.inspect(handle)["phase"], "dispatch-unresolved")
        restarted_boundary = JournalBoundPriceLabsTransport(
            journal=restarted_journal, handle=handle, delegate=probe)
        with self.assertRaisesRegex(PilotDispatchError, "^journal-not-reserved$"):
            restarted_boundary.request(*args, **kwargs)
        self.assertEqual(len(probe.calls), 1)

    def test_interruption_after_marker_stays_unresolved_and_replay_is_blocked(self):
        journal, handle, probe, boundary, args, kwargs = self.setup_execution(
            error=KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            boundary.request(*args, **kwargs)
        self.assertEqual(probe.calls[0]["phase_at_send"], "dispatch-unresolved")
        self.assertEqual(journal.inspect(handle)["phase"], "dispatch-unresolved")
        reopened = JournalBoundPriceLabsTransport(
            journal=PilotExecutionJournal(journal.root), handle=handle, delegate=probe)
        with self.assertRaisesRegex(PilotDispatchError, "^journal-not-reserved$"):
            reopened.request(*args, **kwargs)
        self.assertEqual(len(probe.calls), 1)


if __name__ == "__main__":
    unittest.main()

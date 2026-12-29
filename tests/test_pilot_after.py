"""Synthetic after-evidence orchestration; all provider reads use local fixtures."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_pilot_binding as support
from ratelette.pilot_after import (
    PilotAfterEvidenceError, assess_pilot_after_restart,
    collect_and_archive_pilot_after,
)
from ratelette.pilot_collection import PilotCollectionError, CollectedPilotEvidence, _canonical
from ratelette.pilot_archive import PilotArchiveError, PilotEvidenceArchive


class PilotAfterEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotBindingTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.collector = self.fixture.fixture.collector

    def seal(self, outcome="accepted"):
        if outcome != "not-sent":
            self.fixture.journal.start_dispatch(self.fixture.handle)
        self.fixture.journal.record_receipt(
            self.fixture.handle, outcome=outcome,
            http_status=200 if outcome == "accepted" else None)

    def capture(self, **changes):
        inputs = dict(
            collector=self.collector, archive=self.fixture.archive,
            journal=self.fixture.journal, handle=self.fixture.handle,
            approved_plan=self.fixture.plan, before=self.fixture.before)
        inputs.update(changes)
        return collect_and_archive_pilot_after(**inputs)

    def archive_file(self):
        return self.fixture.archive.root / (
            "archive_" + self.fixture.handle.execution_id + ".json")

    def test_sealed_execution_collects_once_and_archives_without_authority(self):
        self.seal()
        calls_before = len(self.fixture.fixture.opener.calls)
        result = self.capture()
        self.assertFalse(result.recovered_existing)
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls_before + 3)
        packet = self.fixture.archive.inspect(
            journal=self.fixture.journal, handle=result.evidence_handle)
        self.assertEqual(packet["collection_records"]["before"]["record_hash"],
                         self.fixture.before.record_hash)
        self.assertEqual(packet["collection_records"]["after"]["phase"], "after")
        self.assertEqual(packet["journal_records"]["phase"], "accepted-unverified")
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete", "automation_ready"):
            self.assertIs(getattr(result, flag), False)
            self.assertIs(packet[flag], False)

    def test_restart_reuses_verified_archive_without_provider_read(self):
        self.seal()
        first = self.capture()
        reopened = PilotEvidenceArchive(self.fixture.archive.root)
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            second = self.capture(archive=reopened)
        self.assertTrue(second.recovered_existing)
        self.assertEqual(second.evidence_handle, first.evidence_handle)
        self.assertFalse(second.automatic_retry_allowed)

    def test_existing_archive_refuses_a_different_before_packet(self):
        other_before = self.collector.collect(stay_date="2026-11-21", phase="before")
        self.seal()
        self.capture()
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-archive-blocked$"):
                self.capture(before=other_before)

    def test_unsealed_journal_blocks_before_any_provider_read(self):
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-journal-unresolved$"):
                self.capture()
            self.fixture.journal.start_dispatch(self.fixture.handle)
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-journal-unresolved$"):
                self.capture()
        self.assertFalse(self.archive_file().exists())

    def test_wrong_plan_collector_scope_or_before_route_blocks_before_read(self):
        self.seal()
        wrong_plan = dict(self.fixture.plan, id="wrong-plan")
        wrong_scope = self.collector.listing_id
        try:
            self.collector.listing_id = "other-listing"
            with patch.object(self.collector, "collect",
                              side_effect=AssertionError("unexpected provider read")):
                with self.assertRaisesRegex(PilotAfterEvidenceError,
                                            "^after-input-invalid$"):
                    self.capture()
        finally:
            self.collector.listing_id = wrong_scope
        before = self.fixture.before.as_dict()
        before["provenance"]["nowistay"][-1]["route"] = "/public/v1/properties/42/calendar"
        forged = CollectedPilotEvidence(_canonical(before))
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            for changed in ({"approved_plan": wrong_plan}, {"before": forged}):
                with self.subTest(changed=list(changed)), self.assertRaisesRegex(
                    PilotAfterEvidenceError, "^after-input-invalid$"):
                    self.capture(**changed)
        self.assertFalse(self.archive_file().exists())

    def test_failed_collection_remains_sealed_without_archive_or_retry(self):
        self.seal()
        with patch.object(self.collector, "collect",
                          side_effect=PilotCollectionError("PRIVATE_PATH")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-collection-unavailable$") as raised:
                self.capture()
        self.assertNotIn("PRIVATE_PATH", str(raised.exception))
        self.assertFalse(self.archive_file().exists())
        self.assertEqual(self.fixture.journal.inspect(self.fixture.handle)["phase"],
                         "accepted-unverified")

    def test_unexpected_collector_failure_is_redacted(self):
        self.seal()
        with patch.object(self.collector, "collect",
                          side_effect=RuntimeError("PRIVATE_PROVIDER_DETAIL")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-collection-unavailable$") as raised:
                self.capture()
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(raised.exception))
        self.assertFalse(self.archive_file().exists())

    def test_partial_archive_blocks_without_new_provider_read(self):
        self.seal()
        self.archive_file().write_text('{"record":')
        self.archive_file().chmod(0o600)
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-archive-blocked$"):
                self.capture()
        self.assertEqual(self.archive_file().read_text(), '{"record":')

    def test_archive_failure_after_read_blocks_all_later_provider_reads(self):
        self.seal()
        calls_before = len(self.fixture.fixture.opener.calls)
        with patch("ratelette.pilot_after.archive_collected_pilot_pair",
                   side_effect=PilotArchiveError("PRIVATE_ARCHIVE_DETAIL")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-archive-blocked$") as raised:
                self.capture()
        self.assertNotIn("PRIVATE_ARCHIVE_DETAIL", str(raised.exception))
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls_before + 3)
        self.assertFalse(self.archive_file().exists())
        marker = self.fixture.archive.root / (
            "after_attempt_" + self.fixture.handle.execution_id + ".json")
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        reopened = PilotEvidenceArchive(self.fixture.archive.root)
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-archive-blocked$"):
                self.capture(archive=reopened)
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls_before + 3)

    def test_failed_first_read_still_consumes_attempt_until_manual_review(self):
        self.seal()
        with patch.object(self.collector, "collect",
                          side_effect=PilotCollectionError("unavailable")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-collection-unavailable$"):
                self.capture()
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-archive-blocked$"):
                self.capture()

    def test_not_sent_receipt_still_archives_blocked_evidence_without_retry(self):
        self.seal("not-sent")
        result = self.capture()
        packet = self.fixture.archive.inspect(
            journal=self.fixture.journal, handle=result.evidence_handle)
        self.assertEqual(packet["journal_records"]["phase"], "not-sent")
        self.assertEqual(packet["verification"]["blocking_codes"],
                         ["transport-unresolved"])
        self.assertFalse(result.automatic_retry_allowed)
        self.assertFalse(packet["automatic_retry_allowed"])

    def test_malformed_after_collection_cannot_create_archive(self):
        self.seal()
        malformed = self.fixture.before.as_dict()
        malformed["phase"] = "after"
        after = CollectedPilotEvidence(_canonical(malformed))
        with patch.object(self.collector, "collect", return_value=after):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-archive-blocked$"):
                self.capture()
        self.assertFalse(self.archive_file().exists())


    def restart(self, **changes):
        inputs = dict(
            archive=self.fixture.archive, journal=self.fixture.journal,
            handle=self.fixture.handle)
        inputs.update(changes)
        return assess_pilot_after_restart(**inputs)

    def assert_no_authority(self, assessment):
        self.assertTrue(assessment.manual_review_required)
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete",
                     "automation_ready"):
            self.assertIs(getattr(assessment, flag), False)

    def test_restart_unsealed_does_not_consult_archive_or_provider(self):
        with patch.object(self.fixture.archive, "read_after_attempt_state",
                          side_effect=AssertionError("archive was read")), \
             patch.object(self.collector, "collect",
                          side_effect=AssertionError("provider was read")):
            reserved = self.restart()
            self.assertEqual(reserved.status, "journal-unsealed")
            self.assertEqual(reserved.journal_phase, "reserved")
            self.fixture.journal.start_dispatch(self.fixture.handle)
            dispatched = self.restart()
            self.assertEqual(dispatched.status, "journal-unsealed")
            self.assertEqual(dispatched.journal_phase, "dispatch-unresolved")
        self.assertIsNone(dispatched.evidence_handle)
        self.assert_no_authority(dispatched)

    def test_restart_sealed_without_local_after_evidence_is_manual_review(self):
        self.seal()
        calls = len(self.fixture.fixture.opener.calls)
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("provider was read")):
            assessment = self.restart()
        self.assertEqual(assessment.status, "no-local-after-evidence")
        self.assertIsNone(assessment.evidence_handle)
        self.assertFalse(assessment.attempt_recorded)
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls)
        self.assertFalse(self.archive_file().exists())
        self.assert_no_authority(assessment)

    def test_restart_after_failed_collection_reports_unresolved_attempt(self):
        self.seal()
        with patch.object(self.collector, "collect",
                          side_effect=PilotCollectionError("PRIVATE_PROVIDER_DETAIL")):
            with self.assertRaises(PilotAfterEvidenceError):
                self.capture()
        reopened = PilotEvidenceArchive(self.fixture.archive.root)
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("provider was read")):
            assessment = self.restart(archive=reopened)
        self.assertEqual(assessment.status, "attempt-unresolved")
        self.assertTrue(assessment.attempt_recorded)
        self.assertIsNone(assessment.evidence_handle)
        self.assert_no_authority(assessment)

    def test_restart_recovers_complete_bound_archive_without_provider_read(self):
        self.seal()
        result = self.capture()
        reopened = PilotEvidenceArchive(self.fixture.archive.root)
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("provider was read")):
            assessment = self.restart(archive=reopened)
        self.assertEqual(assessment.status, "archived-after-evidence")
        self.assertEqual(assessment.evidence_handle, result.evidence_handle)
        self.assertTrue(assessment.attempt_recorded)
        self.assert_no_authority(assessment)

    def test_restart_complete_archive_without_attempt_marker_blocks(self):
        self.seal()
        self.capture()
        marker = self.fixture.archive.root / (
            "after_attempt_" + self.fixture.handle.execution_id + ".json")
        marker.unlink()
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("provider was read")):
            with self.assertRaisesRegex(PilotAfterEvidenceError,
                                        "^after-restart-archive-blocked$"):
                self.restart()

    def test_restart_marker_later_than_archive_blocks(self):
        self.seal()
        self.capture()
        marker = self.fixture.archive.root / (
            "after_attempt_" + self.fixture.handle.execution_id + ".json")
        data = json.loads(marker.read_text())
        data["recorded_at"] = "2099-01-01T00:00:00+00:00"
        marker.write_text(json.dumps(data))
        with self.assertRaisesRegex(PilotAfterEvidenceError,
                                    "^after-restart-archive-blocked$"):
            self.restart()

    def test_restart_invalid_marker_and_partial_archive_block_safely(self):
        self.seal()
        marker = self.fixture.archive.root / (
            "after_attempt_" + self.fixture.handle.execution_id + ".json")
        marker.write_text('{"recorded_at": 2}')
        marker.chmod(0o600)
        with self.assertRaisesRegex(PilotAfterEvidenceError,
                                    "^after-restart-archive-blocked$"):
            self.restart()
        marker.unlink()
        self.archive_file().write_text('{"record":')
        self.archive_file().chmod(0o600)
        with self.assertRaisesRegex(PilotAfterEvidenceError,
                                    "^after-restart-archive-blocked$"):
            self.restart()

    def test_restart_rejects_coercive_numeric_marker_identity(self):
        self.seal()
        self.fixture.archive.reserve_after_collection_attempt(
            journal=self.fixture.journal, execution=self.fixture.handle)
        marker = self.fixture.archive.root / (
            "after_attempt_" + self.fixture.handle.execution_id + ".json")
        data = json.loads(marker.read_text())
        data["journal_storage_identity"][0] = float(data["journal_storage_identity"][0])
        marker.write_text(json.dumps(data))
        with self.assertRaisesRegex(PilotAfterEvidenceError,
                                    "^after-restart-archive-blocked$"):
            self.restart()

    def test_restart_rejects_mismatched_journal_handle_without_private_detail(self):
        self.seal()
        from ratelette.pilot_journal import PilotExecutionHandle
        altered = PilotExecutionHandle(
            self.fixture.handle.execution_id,
            self.fixture.handle.plan_hash,
            "0" * 64)
        with self.assertRaisesRegex(PilotAfterEvidenceError,
                                    "^after-restart-journal-unresolved$"):
            self.restart(handle=altered)


if __name__ == "__main__":
    unittest.main()

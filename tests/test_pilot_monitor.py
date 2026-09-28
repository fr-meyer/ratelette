"""Synthetic read-only pilot monitor classifications."""
import copy
import unittest
from pathlib import Path
from unittest.mock import patch

import test_pilot_after as support
from ratelette.pilot_monitor import PilotMonitorError, assess_pilot_monitor


class PilotMonitorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    @property
    def execution(self):
        return self.fixture.fixture

    def assess(self):
        return assess_pilot_monitor(
            archive=self.execution.archive, journal=self.execution.journal,
            handle=self.execution.handle)

    def packet(self):
        evidence = self.execution.archive.find_sealed_handle(
            journal=self.execution.journal, execution=self.execution.handle)
        return self.execution.archive.inspect(
            journal=self.execution.journal, handle=evidence)

    def assert_no_authority(self, result):
        self.assertTrue(result.manual_review_required)
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete",
                     "automation_ready"):
            self.assertIs(getattr(result, flag), False)

    def test_unsealed_and_absent_after_evidence_never_authorize_action(self):
        result = self.assess()
        self.assertEqual(result.status, "journal-unsealed")
        self.assert_no_authority(result)
        self.fixture.seal()
        result = self.assess()
        self.assertEqual(result.status, "no-local-after-evidence")
        self.assert_no_authority(result)

    def test_attempt_without_archive_requires_manual_reconciliation(self):
        self.fixture.seal()
        self.execution.archive.reserve_after_collection_attempt(
            journal=self.execution.journal, execution=self.execution.handle)
        result = self.assess()
        self.assertEqual(result.status, "attempt-unresolved")
        self.assert_no_authority(result)

    def test_archived_blocked_evidence_is_read_only_and_manual(self):
        self.fixture.seal()
        self.fixture.capture()
        journal_root = Path(self.execution.journal.root)
        archive_root = Path(self.execution.archive.root)
        before = (sorted(p.name for p in journal_root.iterdir()),
                  sorted(p.name for p in archive_root.iterdir()))
        calls = len(self.fixture.fixture.fixture.opener.calls)
        result = self.assess()
        self.assertEqual(result.status, "evidence-blocked-manual-review")
        self.assertEqual(len(self.fixture.fixture.fixture.opener.calls), calls)
        self.assertEqual(
            (sorted(p.name for p in journal_root.iterdir()),
             sorted(p.name for p in archive_root.iterdir())), before)
        self.assert_no_authority(result)

    def test_recovery_candidate_is_only_manual_review(self):
        self.fixture.seal()
        self.fixture.capture()
        packet = copy.deepcopy(self.packet())
        packet["verification"]["blocking_codes"] = ["downstream-price-mismatch"]
        packet["recovery"].update(
            status="recovery-review-needed",
            verification_blocking_codes=["downstream-price-mismatch"],
            recovery_review_required=True,
            review_candidate={
                "requires_new_exact_owner_approval": True,
                "requires_fresh_provider_readback": True,
            })
        with patch.object(self.execution.archive, "inspect", return_value=packet):
            result = self.assess()
        self.assertEqual(result.status, "recovery-candidate-manual-review")
        self.assert_no_authority(result)

    def test_matched_reports_still_require_manual_review(self):
        self.fixture.seal()
        self.fixture.capture()
        packet = copy.deepcopy(self.packet())
        packet["verification"].update(
            status="after-state-matched", after_state_matched=True,
            blocking_codes=[])
        packet["recovery"].update(
            status="no-recovery-indicated",
            verification_status="after-state-matched",
            verification_blocking_codes=[], blocking_codes=[],
            review_candidate=None, recovery_review_required=False)
        with patch.object(self.execution.archive, "inspect", return_value=packet):
            result = self.assess()
        self.assertEqual(result.status, "matched-evidence-manual-review")
        self.assert_no_authority(result)

    def test_nonaccepted_transport_never_reports_match(self):
        self.fixture.seal("not-sent")
        self.fixture.capture()
        result = self.assess()
        self.assertEqual(result.status, "transport-not-accepted")
        self.assert_no_authority(result)

    def test_archive_without_attempt_marker_stops_safely(self):
        self.fixture.seal()
        self.fixture.capture()
        marker = (Path(self.execution.archive.root) /
                  ("after_attempt_" + self.execution.handle.execution_id + ".json"))
        marker.unlink()
        with self.assertRaisesRegex(
            PilotMonitorError, "^monitor-local-evidence-unresolved$"):
            self.assess()

    def test_invalid_archive_and_inputs_have_safe_errors(self):
        with self.assertRaisesRegex(PilotMonitorError, "^monitor-input-invalid$"):
            assess_pilot_monitor(
                archive=None, journal=self.execution.journal,
                handle=self.execution.handle)
        self.fixture.seal()
        self.fixture.capture()
        with patch.object(self.execution.archive, "inspect",
                          side_effect=OSError("PRIVATE_DETAIL")):
            with self.assertRaisesRegex(
                PilotMonitorError, "^monitor-archive-unresolved$") as error:
                self.assess()
        self.assertNotIn("PRIVATE_DETAIL", str(error.exception))


if __name__ == "__main__":
    unittest.main()

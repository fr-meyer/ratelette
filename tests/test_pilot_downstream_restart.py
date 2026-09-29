"""Synthetic downstream restart classification; provider calls use local fixtures."""
import unittest
from unittest.mock import patch

import test_pilot_after as support
from ratelette.pilot_downstream_archive import seal_supplied_pilot_downstream
from ratelette.pilot_downstream_restart import (
    PilotDownstreamRestartError, assess_pilot_downstream_restart,
)


class PilotDownstreamRestartTests(unittest.TestCase):
    def setUp(self):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.execution = fixture.fixture
        self.archive = self.execution.archive
        self.journal = self.execution.journal
        self.handle = self.execution.handle

    def inspect(self):
        return assess_pilot_downstream_restart(
            archive=self.archive, journal=self.journal, execution=self.handle)

    def reserve(self):
        self.archive.reserve_downstream_collection_attempt(
            journal=self.journal, execution=self.handle)

    def seal(self):
        price = self.fixture.collector.collect(
            stay_date="2026-11-21", phase="after")
        later = self.fixture.collector.collect(
            stay_date="2026-11-21", phase="after")
        return seal_supplied_pilot_downstream(
            archive=self.archive, journal=self.journal, execution=self.handle,
            pricelabs_followup=price, nowistay_followup=later)

    def assert_no_authority(self, result):
        self.assertTrue(result.manual_review_required)
        for key in ("writes_enabled", "provider_writes_enabled",
                    "source_authentication_proven", "automatic_retry_allowed",
                    "rollback_authorized", "live_pilot_complete",
                    "automation_ready", "changed_price_propagation_proven"):
            self.assertIs(getattr(result, key), False)

    def test_no_local_attempt_is_only_a_manual_observation(self):
        self.fixture.seal()
        self.fixture.capture()
        result = self.inspect()
        self.assertEqual(result.status, "no-local-downstream-attempt")
        self.assertEqual(result.attempt_status, "no-local-downstream-attempt")
        self.assertIsNone(result.evidence_handle)
        self.assertFalse(result.downstream_evidence_persisted)
        self.assert_no_authority(result)

    def test_consumed_attempt_without_pair_stays_unresolved(self):
        self.fixture.seal()
        self.fixture.capture()
        self.reserve()
        result = self.inspect()
        self.assertEqual(result.status, "attempt-unresolved")
        self.assertEqual(result.attempt_status, "attempt-recorded")
        self.assertIsNone(result.evidence_handle)
        self.assertFalse(result.downstream_evidence_persisted)
        self.assert_no_authority(result)

    def test_verified_pair_is_recovered_without_provider_read(self):
        self.fixture.seal()
        self.fixture.capture()
        self.reserve()
        sealed = self.seal()
        with patch.object(self.fixture.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            result = self.inspect()
        self.assertEqual(result.status, "archived-downstream-evidence")
        self.assertEqual(result.evidence_handle, sealed.evidence_handle)
        self.assertEqual(result.assessment_status, sealed.assessment_status)
        self.assertEqual(result.blocking_codes, sealed.blocking_codes)
        self.assertTrue(result.downstream_evidence_persisted)
        self.assert_no_authority(result)

    def test_partial_pair_blocks_classification(self):
        self.fixture.seal()
        self.fixture.capture()
        self.reserve()
        pair = self.archive.root / (
            "downstream_pair_" + self.handle.execution_id + ".json")
        pair.write_text("{")
        pair.chmod(0o600)
        with patch.object(self.fixture.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            with self.assertRaisesRegex(
                PilotDownstreamRestartError,
                "^downstream-restart-archive-blocked$",
            ):
                self.inspect()
        self.assertEqual(pair.read_text(), "{")

    def test_orphan_pair_without_marker_blocks_classification(self):
        self.fixture.seal()
        self.fixture.capture()
        self.reserve()
        self.seal()
        marker = self.archive.root / (
            "downstream_attempt_" + self.handle.execution_id + ".json")
        marker.unlink()
        with self.assertRaisesRegex(
            PilotDownstreamRestartError,
            "^downstream-restart-archive-blocked$",
        ):
            self.inspect()

    def test_unaccepted_immediate_source_blocks(self):
        self.fixture.seal("not-sent")
        self.fixture.capture()
        with self.assertRaisesRegex(
            PilotDownstreamRestartError,
            "^downstream-restart-source-blocked$",
        ):
            self.inspect()


if __name__ == "__main__":
    unittest.main()

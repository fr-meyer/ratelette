"""One-use downstream read marker with synthetic private archive only."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_pilot_after as support
from ratelette.pilot_archive import PilotArchiveError, PilotEvidenceArchive


class PilotDownstreamAttemptTests(unittest.TestCase):
    def setUp(self):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.execution = fixture.fixture
        self.archive = self.execution.archive
        self.journal = self.execution.journal
        self.handle = self.execution.handle

    def reserve(self, archive=None):
        return (archive or self.archive).reserve_downstream_collection_attempt(
            journal=self.journal, execution=self.handle)

    def inspect(self, archive=None):
        return (archive or self.archive).read_downstream_attempt_state(
            journal=self.journal, execution=self.handle)

    def test_one_attempt_is_durable_across_restart_without_provider_read(self):
        self.fixture.seal()
        immediate = self.fixture.capture()
        root = self.archive.root
        with patch.object(self.fixture.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            absent = self.inspect()
            marker = self.reserve()
            reopened = PilotEvidenceArchive(root)
            recorded = self.inspect(reopened)
        self.assertEqual(absent.status, "no-local-downstream-attempt")
        self.assertEqual(marker.status, recorded.status)
        self.assertEqual(recorded.status, "attempt-recorded")
        self.assertEqual(recorded.execution_id, self.handle.execution_id)
        self.assertEqual(marker.marker_hash, recorded.marker_hash)
        self.assertEqual(recorded.immediate_archive_hash,
                         immediate.evidence_handle.record_hash)
        self.assertTrue(recorded.manual_review_required)
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete",
                     "automation_ready"):
            self.assertIs(getattr(recorded, flag), False)
        marker_file = root / ("downstream_attempt_" + self.handle.execution_id + ".json")
        self.assertEqual(marker_file.stat().st_mode & 0o777, 0o600)

    def test_duplicate_attempt_is_consumed_even_after_restart(self):
        self.fixture.seal()
        self.fixture.capture()
        first = self.reserve()
        reopened = PilotEvidenceArchive(self.archive.root)
        with self.assertRaisesRegex(
            PilotArchiveError, "^downstream-attempt-consumed$"
        ):
            self.reserve(reopened)
        self.assertEqual(self.inspect(reopened).marker_hash, first.marker_hash)

    def test_missing_immediate_archive_blocks_before_marker(self):
        self.fixture.seal()
        with self.assertRaisesRegex(
            PilotArchiveError, "^downstream-source-unresolved$"
        ):
            self.reserve()
        self.assertFalse(any(self.archive.root.glob("downstream_attempt_*.json")))

    def test_unaccepted_transport_blocks_downstream_attempt(self):
        self.fixture.seal("not-sent")
        self.fixture.capture()
        with self.assertRaisesRegex(
            PilotArchiveError, "^downstream-source-unresolved$"
        ):
            self.reserve()
        self.assertFalse(any(self.archive.root.glob("downstream_attempt_*.json")))

    def test_marker_bound_to_immediate_archive_hash(self):
        self.fixture.seal()
        self.fixture.capture()
        self.reserve()
        marker_file = self.archive.root / (
            "downstream_attempt_" + self.handle.execution_id + ".json")
        payload = json.loads(marker_file.read_text())
        payload["immediate_archive_hash"] = "0" * 64
        marker_file.write_text(json.dumps(payload))
        with self.assertRaisesRegex(
            PilotArchiveError, "^downstream-attempt-invalid$"
        ):
            self.inspect()
        with self.assertRaisesRegex(
            PilotArchiveError, "^downstream-attempt-consumed$"
        ):
            self.reserve()

    def test_partial_marker_remains_a_manual_stop(self):
        self.fixture.seal()
        self.fixture.capture()
        marker_file = self.archive.root / (
            "downstream_attempt_" + self.handle.execution_id + ".json")
        marker_file.write_text("{")
        marker_file.chmod(0o600)
        for operation in (self.inspect, self.reserve):
            with self.subTest(operation=operation.__name__), self.assertRaises(
                PilotArchiveError
            ):
                operation()
        self.assertEqual(marker_file.read_text(), "{")


if __name__ == "__main__":
    unittest.main()

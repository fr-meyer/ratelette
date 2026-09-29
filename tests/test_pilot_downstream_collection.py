"""Synthetic bounded downstream collection; provider reads use local fixtures."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import test_pilot_after as support
from ratelette.pilot_collection import PilotCollectionError
from ratelette.pilot_downstream_collection import (
    PilotDownstreamCollectionError, collect_and_archive_pilot_downstream,
)
from ratelette.pilot_downstream_restart import assess_pilot_downstream_restart


class PilotDownstreamCollectionTests(unittest.TestCase):
    def setUp(self):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        fixture.seal()
        fixture.capture()
        self.archive = fixture.fixture.archive
        self.journal = fixture.fixture.journal
        self.execution = fixture.fixture.handle
        self.collector = fixture.collector
        self.start = datetime.now(timezone.utc)
        self.end = self.start + timedelta(minutes=5)

    def run_collection(self, **changes):
        inputs = dict(
            archive=self.archive, journal=self.journal,
            execution=self.execution, collector=self.collector,
            window_start=self.start, window_end=self.end)
        inputs.update(changes)
        return collect_and_archive_pilot_downstream(**inputs)

    def restart(self):
        return assess_pilot_downstream_restart(
            archive=self.archive, journal=self.journal,
            execution=self.execution)

    def test_two_reads_follow_marker_and_seal_one_private_pair(self):
        original = self.collector.collect
        calls = []

        def observed(*, stay_date, phase):
            self.assertEqual(self.restart().status, "attempt-unresolved")
            calls.append((stay_date, phase))
            return original(stay_date=stay_date, phase=phase)

        with patch.object(self.collector, "collect", side_effect=observed):
            result = self.run_collection()
        self.assertEqual(calls, [("2026-11-21", "after")] * 2)
        self.assertEqual(self.restart().status, "archived-downstream-evidence")
        self.assertEqual(result.evidence_handle,
                         self.restart().evidence_handle)
        self.assertTrue(result.manual_review_required)
        self.assertTrue(result.downstream_evidence_persisted)
        for key in ("writes_enabled", "provider_writes_enabled",
                    "source_authentication_proven", "automatic_retry_allowed",
                    "rollback_authorized", "live_pilot_complete",
                    "automation_ready", "changed_price_propagation_proven"):
            self.assertIs(getattr(result, key), False)

    def test_repeat_is_blocked_before_provider_read(self):
        self.run_collection()
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-consumed$",
            ):
                self.run_collection()

    def test_wrong_scope_and_closed_window_leave_marker_absent(self):
        original = self.collector.property_id
        self.collector.property_id = "999"
        try:
            with patch.object(self.collector, "collect",
                              side_effect=AssertionError("unexpected read")):
                with self.assertRaisesRegex(
                    PilotDownstreamCollectionError,
                    "^downstream-collection-source-blocked$",
                ):
                    self.run_collection()
        finally:
            self.collector.property_id = original
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected read")), patch(
            "ratelette.pilot_downstream_collection._now",
            return_value=self.end + timedelta(seconds=1),
        ):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-window-closed$",
            ):
                self.run_collection()
        self.assertEqual(self.restart().status, "no-local-downstream-attempt")

    def test_unaccepted_immediate_source_blocks_before_marker(self):
        # A second fixture with a not-sent receipt cannot reserve downstream.
        other = support.PilotAfterEvidenceTests(methodName="runTest")
        other.setUp()
        self.addCleanup(other.doCleanups)
        other.seal("not-sent")
        other.capture()
        with patch.object(other.collector, "collect",
                          side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-source-blocked$",
            ):
                self.run_collection(
                    archive=other.fixture.archive,
                    journal=other.fixture.journal,
                    execution=other.fixture.handle,
                    collector=other.collector)

    def test_pair_appearing_between_preflight_and_reservation_blocks_read(self):
        from ratelette.pilot_downstream_restart import (
            assess_pilot_downstream_restart as original_assessment,
        )
        pair = self.archive.root / (
            "downstream_pair_" + self.execution.execution_id + ".json")

        def inject_orphan(**kwargs):
            state = original_assessment(**kwargs)
            pair.write_text("{")
            pair.chmod(0o600)
            return state

        with patch(
            "ratelette.pilot_downstream_collection.assess_pilot_downstream_restart",
            side_effect=inject_orphan,
        ), patch.object(
            self.collector, "collect",
            side_effect=AssertionError("unexpected read"),
        ):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-consumed$",
            ):
                self.run_collection()
        marker = self.archive.root / (
            "downstream_attempt_" + self.execution.execution_id + ".json")
        self.assertFalse(marker.exists())
        self.assertEqual(pair.read_text(), "{")

    def test_naive_or_overlong_window_rejected_before_marker(self):
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-input-invalid$",
            ):
                self.run_collection(window_start=self.start.replace(tzinfo=None))
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-input-invalid$",
            ):
                self.run_collection(
                    window_end=self.start + timedelta(minutes=11))
        self.assertEqual(self.restart().status, "no-local-downstream-attempt")

    def test_first_read_failure_consumes_marker_without_retry(self):
        with patch.object(
            self.collector, "collect",
            side_effect=PilotCollectionError("PRIVATE_PROVIDER_DETAIL"),
        ):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-unavailable$",
            ) as raised:
                self.run_collection()
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(raised.exception))
        self.assertEqual(self.restart().status, "attempt-unresolved")
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-consumed$",
            ):
                self.run_collection()

    def test_second_read_failure_consumes_marker_and_keeps_pair_absent(self):
        original = self.collector.collect
        calls = []

        def observed(*, stay_date, phase):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("PRIVATE_SECOND_READ")
            return original(stay_date=stay_date, phase=phase)

        with patch.object(self.collector, "collect", side_effect=observed):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-unavailable$",
            ) as raised:
                self.run_collection()
        self.assertNotIn("PRIVATE_SECOND_READ", str(raised.exception))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.restart().status, "attempt-unresolved")

    def test_window_closes_after_first_packet_without_second_read(self):
        original = self.collector.collect
        calls = []

        def observed(*, stay_date, phase):
            calls.append(1)
            return original(stay_date=stay_date, phase=phase)

        with patch(
            "ratelette.pilot_downstream_collection._now",
            side_effect=[
                self.start + timedelta(microseconds=1),
                self.start + timedelta(microseconds=2),
                self.start + timedelta(microseconds=3),
                self.end,
            ],
        ), patch.object(self.collector, "collect", side_effect=observed):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-window-closed$",
            ):
                self.run_collection()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.restart().status, "attempt-unresolved")

    def test_first_read_overruns_window_without_second_read(self):
        original = self.collector.collect
        calls = []

        def observed(*, stay_date, phase):
            calls.append(1)
            return original(stay_date=stay_date, phase=phase)

        with patch(
            "ratelette.pilot_downstream_collection._now",
            side_effect=[
                self.start + timedelta(microseconds=1),
                self.start + timedelta(microseconds=2),
                self.end,
            ],
        ), patch.object(self.collector, "collect", side_effect=observed):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-window-closed$",
            ):
                self.run_collection()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.restart().status, "attempt-unresolved")

    def test_second_read_overruns_window_without_sealing_pair(self):
        original = self.collector.collect
        calls = []

        def observed(*, stay_date, phase):
            calls.append(1)
            return original(stay_date=stay_date, phase=phase)

        with patch(
            "ratelette.pilot_downstream_collection._now",
            side_effect=[
                self.start + timedelta(microseconds=1),
                self.start + timedelta(microseconds=2),
                self.start + timedelta(microseconds=3),
                self.start + timedelta(microseconds=4),
                self.end,
            ],
        ), patch.object(self.collector, "collect", side_effect=observed):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-window-closed$",
            ):
                self.run_collection()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.restart().status, "attempt-unresolved")

    def test_archive_failure_after_two_reads_never_recollects(self):
        with patch(
            "ratelette.pilot_downstream_collection.seal_supplied_pilot_downstream",
            side_effect=RuntimeError("PRIVATE_ARCHIVE_DETAIL"),
        ):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-archive-blocked$",
            ) as raised:
                self.run_collection()
        self.assertNotIn("PRIVATE_ARCHIVE_DETAIL", str(raised.exception))
        self.assertEqual(self.restart().status, "attempt-unresolved")
        with patch.object(self.collector, "collect",
                          side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(
                PilotDownstreamCollectionError,
                "^downstream-collection-consumed$",
            ):
                self.run_collection()


if __name__ == "__main__":
    unittest.main()

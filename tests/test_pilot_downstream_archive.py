"""Private downstream pair archive tests; provider calls use local fixtures."""
import json
import unittest
from unittest.mock import patch

import test_pilot_after as support
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_downstream_archive import (
    PilotDownstreamArchiveError, inspect_sealed_pilot_downstream,
    seal_supplied_pilot_downstream,
)


class PilotDownstreamArchiveTests(unittest.TestCase):
    def setUp(self):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.execution = fixture.fixture
        self.archive = self.execution.archive
        self.journal = self.execution.journal
        self.handle = self.execution.handle

    def prepare(self):
        self.fixture.seal()
        self.fixture.capture()
        self.archive.reserve_downstream_collection_attempt(
            journal=self.journal, execution=self.handle)

    def collect(self):
        return self.fixture.collector.collect(
            stay_date="2026-11-21", phase="after")

    def seal(self, price, later, *, archive=None):
        return seal_supplied_pilot_downstream(
            archive=archive or self.archive, journal=self.journal,
            execution=self.handle, pricelabs_followup=price,
            nowistay_followup=later)

    def inspect(self, *, archive=None):
        return inspect_sealed_pilot_downstream(
            archive=archive or self.archive, journal=self.journal,
            execution=self.handle)

    def file(self):
        return self.archive.root / (
            "downstream_pair_" + self.handle.execution_id + ".json")

    def test_sealed_pair_survives_restart_without_provider_call(self):
        self.prepare()
        price, later = self.collect(), self.collect()
        sealed = self.seal(price, later)
        reopened = PilotEvidenceArchive(self.archive.root)
        with patch.object(self.fixture.collector, "collect",
                          side_effect=AssertionError("unexpected provider read")):
            recovered = self.inspect(archive=reopened)
        self.assertEqual(sealed, recovered)
        self.assertEqual(sealed.assessment_status, "blocked-manual-review")
        self.assertTrue(sealed.blocking_codes)
        self.assertTrue(sealed.manual_review_required)
        self.assertTrue(sealed.downstream_evidence_persisted)
        self.assertEqual(self.file().stat().st_mode & 0o777, 0o600)
        stored = json.loads(self.file().read_text())["record"]
        self.assertEqual(stored["packet_hashes"]["pricelabs"], price.record_hash)
        self.assertEqual(stored["packet_hashes"]["nowistay"], later.record_hash)
        for key in ("writes_enabled", "provider_writes_enabled",
                    "source_authentication_proven", "automatic_retry_allowed",
                    "rollback_authorized", "live_pilot_complete",
                    "automation_ready", "changed_price_propagation_proven"):
            self.assertIs(getattr(recovered, key), False)
            self.assertIs(stored[key], False)

    def test_matching_changed_price_stays_manual_after_seal(self):
        provider = self.execution.fixture
        provider.opener.responses["/listing_prices"]["data"][0]["prices"][0]["price"] = "180"
        self.execution.before = provider.collect("before")
        provider.opener.responses["/listing_prices"]["data"][0]["prices"][0]["price"] = "190"
        helper = provider.root / "scripts/openclaw-nowistay-readonly-call.mjs"
        original = helper.read_text()
        self.assertIn('"price":"180"', original)
        helper.write_text(original.replace('"price":"180"', '"price":"190"', 1))
        self.prepare()
        sealed = self.seal(self.collect(), self.collect())
        self.assertEqual(sealed.assessment_status, "matched-candidate-manual-review")
        self.assertEqual(sealed.blocking_codes, ())
        self.assertEqual(self.inspect(), sealed)
        self.assertTrue(sealed.manual_review_required)
        self.assertFalse(sealed.changed_price_propagation_proven)
        self.assertFalse(sealed.live_pilot_complete)

    def test_second_pair_is_refused_and_first_remains_unchanged(self):
        self.prepare()
        first = self.seal(self.collect(), self.collect())
        before = self.file().read_bytes()
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-consumed$"
        ):
            self.seal(self.collect(), self.collect())
        self.assertEqual(self.file().read_bytes(), before)
        self.assertEqual(self.inspect().evidence_handle, first.evidence_handle)

    def test_absent_marker_blocks_storage(self):
        self.fixture.seal()
        self.fixture.capture()
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-source-unresolved$"
        ):
            self.seal(self.collect(), self.collect())
        self.assertFalse(self.file().exists())

    def test_packets_collected_before_marker_are_refused(self):
        self.fixture.seal()
        self.fixture.capture()
        price, later = self.collect(), self.collect()
        self.archive.reserve_downstream_collection_attempt(
            journal=self.journal, execution=self.handle)
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-packet-blocked$"
        ):
            self.seal(price, later)
        self.assertFalse(self.file().exists())

    def test_packet_start_equal_to_marker_is_refused(self):
        from ratelette.pilot_collection import CollectedPilotEvidence, _canonical
        self.prepare()
        price = self.collect().as_dict()
        marker = json.loads((self.archive.root / (
            "downstream_attempt_" + self.handle.execution_id + ".json")).read_text())
        price["collection_started_at"] = marker["recorded_at"]
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-packet-blocked$"
        ):
            self.seal(CollectedPilotEvidence(_canonical(price)), self.collect())
        self.assertFalse(self.file().exists())

    def test_inspection_rejects_equal_marker_time_even_with_rehashed_record(self):
        from ratelette.pilot_archive import _digest
        from ratelette.pilot_collection import CollectedPilotEvidence, _canonical
        self.prepare()
        self.seal(self.collect(), self.collect())
        marker = json.loads((self.archive.root / (
            "downstream_attempt_" + self.handle.execution_id + ".json")).read_text())
        envelope = json.loads(self.file().read_text())
        record = envelope["record"]
        price = record["packets"]["pricelabs"]
        price["collection_started_at"] = marker["recorded_at"]
        price_hash = CollectedPilotEvidence(_canonical(price)).record_hash
        record["packet_hashes"]["pricelabs"] = price_hash
        record["assessment"]["pricelabs_record_hash"] = price_hash
        envelope["record_hash"] = _digest(record)
        self.file().write_text(json.dumps(envelope))
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-invalid$"
        ):
            self.inspect()

    def test_clock_rollback_before_seal_cannot_create_unreadable_archive(self):
        from datetime import datetime, timedelta, timezone
        self.prepare()
        price, later = self.collect(), self.collect()
        completed = datetime.fromisoformat(
            later.as_dict()["collection_completed_at"])
        with patch("ratelette.pilot_downstream_archive.datetime") as clock:
            clock.now.return_value = completed - timedelta(seconds=1)
            with self.assertRaisesRegex(
                PilotDownstreamArchiveError, "^downstream-archive-packet-blocked$"
            ):
                self.seal(price, later)
        with patch("ratelette.pilot_downstream_archive.datetime") as clock:
            clock.now.side_effect = [
                datetime.now(timezone.utc) + timedelta(minutes=1),
                datetime.now(timezone.utc),
            ]
            with self.assertRaisesRegex(
                PilotDownstreamArchiveError, "^downstream-archive-packet-blocked$"
            ):
                self.seal(price, later)
        self.assertFalse(self.file().exists())

    def test_partial_pair_remains_consumed(self):
        self.prepare()
        self.file().write_text("{")
        self.file().chmod(0o600)
        for operation in (
            lambda: self.seal(self.collect(), self.collect()), self.inspect,
        ):
            with self.subTest(operation=operation), self.assertRaises(
                PilotDownstreamArchiveError
            ):
                operation()
        self.assertEqual(self.file().read_text(), "{")

    def test_mutated_retained_packet_is_detected(self):
        self.prepare()
        self.seal(self.collect(), self.collect())
        envelope = json.loads(self.file().read_text())
        envelope["record"]["packets"]["pricelabs"]["scope"]["stay_date"] = "2026-11-22"
        self.file().write_text(json.dumps(envelope))
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-invalid$"
        ):
            self.inspect()

    def test_untrusted_later_route_is_not_retained(self):
        from ratelette.pilot_collection import CollectedPilotEvidence, _canonical
        self.prepare()
        price = self.collect()
        later = self.collect().as_dict()
        later["provenance"]["nowistay"]["tool"] = "wrong_tool"
        with self.assertRaisesRegex(
            PilotDownstreamArchiveError, "^downstream-archive-packet-blocked$"
        ):
            self.seal(price, CollectedPilotEvidence(_canonical(later)))
        self.assertFalse(self.file().exists())


if __name__ == "__main__":
    unittest.main()

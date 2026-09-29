"""Synthetic later pilot observation assessment; no provider request by assessor."""
import unittest

import test_pilot_after as support
from ratelette.pilot_collection import CollectedPilotEvidence, _canonical
from ratelette.pilot_downstream import (
    PilotDownstreamError, assess_supplied_pilot_downstream,
)


class PilotDownstreamTests(unittest.TestCase):
    def setUp(self):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture

    @property
    def execution(self):
        return self.fixture.fixture

    def collect(self):
        return self.fixture.collector.collect(
            stay_date="2026-11-21", phase="after")

    def assess(self, downstream):
        f = self.execution
        return assess_supplied_pilot_downstream(
            archive=f.archive, journal=f.journal, handle=f.handle,
            downstream=downstream)

    def test_later_packet_is_only_an_unpersisted_manual_candidate(self):
        self.fixture.seal()
        self.fixture.capture()
        later = self.collect()
        root = self.execution.archive.root
        before = sorted(path.name for path in root.iterdir())
        result = self.assess(later)
        self.assertEqual(result.status, "blocked-manual-review")
        self.assertEqual(result.verification_status, "blocked")
        self.assertTrue(result.blocking_codes)
        self.assertEqual(result.downstream_record_hash, later.record_hash)
        self.assertEqual(sorted(path.name for path in root.iterdir()), before)
        self.assertTrue(result.manual_review_required)
        for flag in (
            "downstream_evidence_persisted", "changed_price_propagation_proven",
            "source_authentication_proven", "writes_enabled",
            "provider_writes_enabled", "automatic_retry_allowed",
            "rollback_authorized", "live_pilot_complete", "automation_ready",
        ):
            self.assertIs(getattr(result, flag), False)

    def test_missing_immediate_archive_blocks_later_candidate(self):
        self.fixture.seal()
        later = self.collect()
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-source-unresolved$"
        ):
            self.assess(later)

    def test_untrusted_provider_route_blocks_even_with_self_consistent_packet(self):
        self.fixture.seal()
        self.fixture.capture()
        later = self.collect().as_dict()
        later["provenance"]["nowistay"]["tool"] = "untrusted_tool"
        forged = CollectedPilotEvidence(_canonical(later))
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-packet-blocked$"
        ):
            self.assess(forged)

    def test_packet_collected_before_immediate_archive_is_rejected(self):
        self.fixture.seal()
        early = self.collect()
        self.fixture.capture()
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-packet-blocked$"
        ):
            self.assess(early)


if __name__ == "__main__":
    unittest.main()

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

    def assess(self, pricelabs_followup, nowistay_followup):
        f = self.execution
        return assess_supplied_pilot_downstream(
            archive=f.archive, journal=f.journal, handle=f.handle,
            pricelabs_followup=pricelabs_followup,
            nowistay_followup=nowistay_followup)

    def test_later_packet_is_only_an_unpersisted_manual_candidate(self):
        self.fixture.seal()
        self.fixture.capture()
        price = self.collect()
        later = self.collect()
        root = self.execution.archive.root
        before = sorted(path.name for path in root.iterdir())
        result = self.assess(price, later)
        self.assertEqual(result.status, "blocked-manual-review")
        self.assertEqual(result.verification_status, "blocked")
        self.assertTrue(result.blocking_codes)
        self.assertEqual(result.pricelabs_record_hash, price.record_hash)
        self.assertEqual(result.nowistay_record_hash, later.record_hash)
        self.assertEqual(sorted(path.name for path in root.iterdir()), before)
        self.assertTrue(result.manual_review_required)
        for flag in (
            "downstream_evidence_persisted", "changed_price_propagation_proven",
            "source_authentication_proven", "writes_enabled",
            "provider_writes_enabled", "automatic_retry_allowed",
            "rollback_authorized", "live_pilot_complete", "automation_ready",
        ):
            self.assertIs(getattr(result, flag), False)

    def test_matching_changed_price_is_only_an_unpersisted_manual_candidate(self):
        provider = self.execution.fixture
        provider.opener.responses["/listing_prices"]["data"][0]["prices"][0]["price"] = "180"
        self.execution.before = provider.collect("before")
        provider.opener.responses["/listing_prices"]["data"][0]["prices"][0]["price"] = "190"
        helper = provider.root / "scripts/openclaw-nowistay-readonly-call.mjs"
        original = helper.read_text()
        self.assertIn('"price":"180"', original)
        helper.write_text(original.replace('"price":"180"', '"price":"190"', 1))
        self.fixture.seal()
        archived = self.fixture.capture()
        price = self.collect()
        nowistay = self.collect()
        root = self.execution.archive.root
        before = sorted(path.name for path in root.iterdir())
        result = self.assess(price, nowistay)
        self.assertEqual(result.status, "matched-candidate-manual-review")
        self.assertEqual(result.verification_status, "after-state-matched")
        self.assertEqual(result.blocking_codes, ())
        self.assertEqual(result.pricelabs_record_hash, price.record_hash)
        self.assertEqual(result.nowistay_record_hash, nowistay.record_hash)
        self.assertEqual(sorted(path.name for path in root.iterdir()), before)
        self.assertEqual(result.immediate_archive_hash,
                         archived.evidence_handle.record_hash)
        self.assertTrue(result.manual_review_required)
        for flag in (
            "downstream_evidence_persisted", "changed_price_propagation_proven",
            "source_authentication_proven", "writes_enabled",
            "provider_writes_enabled", "automatic_retry_allowed",
            "rollback_authorized", "live_pilot_complete", "automation_ready",
        ):
            self.assertIs(getattr(result, flag), False)

    def test_same_packet_cannot_satisfy_sequential_downstream_order(self):
        self.fixture.seal()
        self.fixture.capture()
        later = self.collect()
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-packet-blocked$"
        ):
            self.assess(later, later)

    def test_missing_immediate_archive_blocks_later_candidate(self):
        self.fixture.seal()
        price = self.collect()
        later = self.collect()
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-source-unresolved$"
        ):
            self.assess(price, later)

    def test_untrusted_provider_route_blocks_even_with_self_consistent_packet(self):
        self.fixture.seal()
        self.fixture.capture()
        price = self.collect()
        later = self.collect().as_dict()
        later["provenance"]["nowistay"]["tool"] = "untrusted_tool"
        forged = CollectedPilotEvidence(_canonical(later))
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-packet-blocked$"
        ):
            self.assess(price, forged)

    def test_packet_collected_before_immediate_archive_is_rejected(self):
        self.fixture.seal()
        early = self.collect()
        self.fixture.capture()
        later = self.collect()
        with self.assertRaisesRegex(
            PilotDownstreamError, "^downstream-packet-blocked$"
        ):
            self.assess(early, later)


if __name__ == "__main__":
    unittest.main()

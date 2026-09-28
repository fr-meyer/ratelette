"""Synthetic in-memory gate assembly; no write gate, journal or provider send."""
from dataclasses import replace
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import test_pilot_before as before_fixtures
from ratelette.comparison import CurrentPrice
from ratelette.evidence.workspace import EvidenceWorkspaceManifest, LocalEvidenceBundle
from ratelette.pilot_gate_assembly import PilotGateAssemblyError, assemble_pilot_gate_report
from ratelette.ranges import PriceRange


class PilotGateAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = before_fixtures.PilotBeforeTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        packet = self.fixture.before.as_dict()
        observed = datetime.fromisoformat(packet["collection_completed_at"])
        self.bundle = LocalEvidenceBundle(
            manifest=EvidenceWorkspaceManifest(
                manifest_path=Path(self.fixture.fixture.tmp.name) / "manifest.json",
                listing_id="demo", property_id="987654",
                ranges=(), current_prices=(), airbnb_tips=(), booking_history=()),
            ranges=[PriceRange(
                listing_id="demo", stay_date="2026-11-21", currency="EUR",
                local_min="130", target="200", local_max="305",
                source="synthetic", evidence_ref="synthetic/range",
                evidence_observed_at=observed)],
            current_prices=[CurrentPrice(
                listing_id="demo", stay_date="2026-11-21", currency="EUR",
                price="190", source="synthetic",
                evidence_ref="synthetic/current", observed_at=observed)],
            airbnb_tips=[], booking_history=[])
        self.safety = {
            "schema_version": "ratelette.plan_safety_report/v1",
            "plan_id": self.fixture.plan["id"], "status": "reviewable",
            "approval_blocked": False, "blocking_codes": [],
        }

    def assemble(self, **changes):
        args = dict(package=self.fixture.package, batch=self.fixture.batch,
                    before=self.fixture.before, safety_report=self.safety,
                    evidence_bundle=self.bundle)
        args.update(changes)
        return assemble_pilot_gate_report(**args)

    def test_exact_before_builds_frozen_evidence_only_report(self):
        calls = len(self.fixture.fixture.opener.calls)
        prepared = self.assemble()
        report = prepared.report()
        self.assertTrue(report["live_apply_ready"])
        self.assertEqual(report["blocking_codes"], [])
        self.assertEqual(report["provider_preflight"]["scope"]["dates"],
                         ["2026-11-21"])
        self.assertEqual(report["plan"]["hash"], prepared.plan_hash)
        self.assertEqual(prepared.collection_hash,
                         self.fixture.before.record_hash)
        self.assertIs(prepared.writes_enabled, False)
        self.assertIs(prepared.provider_writes_enabled, False)
        self.assertIs(prepared.source_authentication_proven, False)
        self.assertIs(prepared.automatic_retry_allowed, False)
        self.assertIs(prepared.rollback_authorized, False)
        self.assertIs(prepared.live_pilot_complete, False)
        self.assertIs(prepared.automation_ready, False)
        report["live_apply_ready"] = False
        self.assertTrue(prepared.report()["live_apply_ready"])
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls)

    def test_blocked_safety_and_wrong_property_fail_closed(self):
        changed = {**self.safety, "approval_blocked": True}
        with self.assertRaisesRegex(PilotGateAssemblyError,
                                    "^pilot-gate-assembly-blocked$"):
            self.assemble(safety_report=changed)
        wrong_manifest = EvidenceWorkspaceManifest(
            manifest_path=self.bundle.manifest.manifest_path,
            listing_id="demo", property_id="other",
            ranges=(), current_prices=(), airbnb_tips=(), booking_history=())
        wrong = replace(self.bundle, manifest=wrong_manifest)
        with self.assertRaises(PilotGateAssemblyError):
            self.assemble(evidence_bundle=wrong)

    def test_missing_or_stale_evidence_blocks_gate_assembly(self):
        missing = replace(self.bundle, ranges=[])
        with self.assertRaises(PilotGateAssemblyError):
            self.assemble(evidence_bundle=missing)
        item = self.bundle.ranges[0]
        stale_range = PriceRange(
            listing_id=item.listing_id, stay_date=item.stay_date,
            currency=item.currency, local_min=item.local_min,
            target=item.target, local_max=item.local_max,
            source=item.source, evidence_ref=item.evidence_ref,
            evidence_observed_at=datetime.now(timezone.utc) - timedelta(days=1))
        stale = replace(self.bundle, ranges=[stale_range])
        with self.assertRaises(PilotGateAssemblyError):
            self.assemble(evidence_bundle=stale)


if __name__ == "__main__":
    unittest.main()

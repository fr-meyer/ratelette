"""Synthetic private input binding; no writer, journal or provider send."""
import json
import unittest
from dataclasses import replace

import test_pilot_gate_assembly as gate_fixtures
from ratelette.approval_ledger import plan_hash
from ratelette.pilot_evidence_reader import PrivatePilotEvidenceBundle
from ratelette.pilot_private_gate_inputs import (
    PilotPrivateInputsError, assemble_pilot_gate_from_private_inputs,
)
from ratelette.pilot_safety_reader import PrivatePilotSafetyReport
from ratelette.safety_policy import PLAN_SAFETY_REPORT_SCHEMA, PlanSafetyPolicy


class PilotPrivateGateInputsTests(unittest.TestCase):
    def setUp(self):
        fixture = gate_fixtures.PilotGateAssemblyTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.report = {
            **fixture.safety,
            "schema_version": PLAN_SAFETY_REPORT_SCHEMA,
            "reference_date": "2026-09-28",
            "policy": PlanSafetyPolicy().as_dict(),
            "summary": {"issues": 0, "approval_blocked": 0, "counts": {}},
            "issues": [],
        }
        self.safety = PrivatePilotSafetyReport(
            json.dumps(self.report, sort_keys=True, separators=(",", ":")).encode(),
            plan_hash(self.report), fixture.fixture.package.plan_hash,
            self.report["plan_id"], self.report["reference_date"],
        )
        self.evidence = PrivatePilotEvidenceBundle(
            fixture.bundle, "a" * 64, (),
        )

    def assemble(self, **changed):
        args = {
            "package": self.fixture.fixture.package,
            "batch": self.fixture.fixture.batch,
            "before": self.fixture.fixture.before,
            "safety": self.safety,
            "evidence": self.evidence,
        }
        args.update(changed)
        return assemble_pilot_gate_from_private_inputs(**args)

    def test_exact_pinned_inputs_build_evidence_only_gate_without_send(self):
        calls = len(self.fixture.fixture.fixture.opener.calls)
        prepared = self.assemble()
        self.assertTrue(prepared.report()["live_apply_ready"])
        self.assertFalse(prepared.writes_enabled)
        self.assertFalse(prepared.provider_writes_enabled)
        self.assertEqual(len(self.fixture.fixture.fixture.opener.calls), calls)

    def test_unbound_plan_or_changed_safety_report_blocks(self):
        with self.assertRaisesRegex(
            PilotPrivateInputsError, "^pilot-private-inputs-blocked$",
        ):
            self.assemble(safety=replace(self.safety, bound_plan_hash="0" * 64))
        with self.assertRaisesRegex(
            PilotPrivateInputsError, "^pilot-private-inputs-blocked$",
        ):
            self.assemble(safety=replace(self.safety, _report_json=b'{"plan_id":"changed"}'))


if __name__ == "__main__":
    unittest.main()

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ratelette.apply_evidence import (
    APPLY_EVIDENCE_SCHEMA,
    CELL_MISMATCHED,
    STATUS_UNRESOLVED,
    STATUS_VERIFIED,
    write_apply_evidence_report,
)
from ratelette.approval_ledger import plan_hash
from ratelette.cli import main


PLAN = {
    "schema_version": "ratelette.plan_envelope/v1",
    "id": "plan-1",
    "created_at": "2026-06-22T10:00:00Z",
    "mode": "review-only",
    "writes_enabled": False,
    "trusted_current_state": True,
    "requires_human_approval": True,
    "approval_status": "reviewable",
    "approval_blockers": [],
    "changes": [
        {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "currency": "EUR",
            "before_price": "250",
            "after_price": "280",
            "delta": "30",
            "delta_percent": "0.1200",
            "reason": "holiday demand",
            "evidence_ref": "review:1",
            "risk_flags": [],
        }
    ],
    "approvals": [],
}


class ApplyEvidenceTests(unittest.TestCase):
    def write_files(self, root: Path, *, after_price: str = "280"):
        plan_path = root / "plan.json"
        gate_path = root / "live-gate-report.json"
        before_path = root / "before.json"
        after_path = root / "after.json"
        plan_path.write_text(json.dumps(PLAN), encoding="utf-8")
        gate_path.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.live_apply_gate/v1",
                    "mode": "live-gate",
                    "live_apply_ready": True,
                    "writes_enabled": False,
                    "provider_writes_enabled": False,
                    "provider": "pricelabs",
                    "pms": "channex",
                    "blocking_codes": [],
                    "plan": {"id": "plan-1", "hash": plan_hash(PLAN), "changes": 1},
                    "scope": {"listing_id": "demo-listing", "dates": ["2026-12-24"]},
                    "after_snapshot": {"required": True, "path": str(after_path)},
                }
            ),
            encoding="utf-8",
        )
        before_path.write_text(json.dumps(self.state_payload("250", "before:1")), encoding="utf-8")
        after_path.write_text(json.dumps(self.state_payload(after_price, "after:1")), encoding="utf-8")
        return plan_path, gate_path, before_path, after_path

    def state_payload(self, price: str, evidence_ref: str):
        return {
            "schema_version": "ratelette.pricelabs.current_state/v1",
            "listing_id": "demo-listing",
            "pms": "channex",
            "items": [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "currency": "EUR",
                    "price": price,
                    "source": "fixture",
                    "evidence_ref": evidence_ref,
                    "observed_at": "2026-06-22T10:00:00Z",
                }
            ],
        }

    def test_apply_evidence_verifies_after_snapshot_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path, gate_path, before_path, after_path = self.write_files(root)
            output_dir = root / "reports-private" / "apply-evidence"

            report = write_apply_evidence_report(
                plan_path=plan_path,
                gate_report_path=gate_path,
                before_snapshot_path=before_path,
                after_snapshot_path=after_path,
                output_dir=output_dir,
                generated_at="2026-06-22T11:00:00Z",
            )

            self.assertEqual(report["schema_version"], APPLY_EVIDENCE_SCHEMA)
            self.assertEqual(report["status"], STATUS_VERIFIED)
            self.assertFalse(report["writes_enabled"])
            self.assertFalse(report["provider_writes_enabled"])
            self.assertEqual(report["cells"][0]["status"], "verified")
            self.assertEqual(report["rollback"]["instructions"][0]["target_price"], "250")
            self.assertFalse(report["rollback"]["automated"])
            self.assertTrue((output_dir / "apply-evidence-report.json").is_file())
            self.assertTrue((output_dir / "rollback-instructions.md").is_file())

    def test_apply_evidence_marks_after_snapshot_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path, gate_path, before_path, after_path = self.write_files(root, after_price="275")

            report = write_apply_evidence_report(
                plan_path=plan_path,
                gate_report_path=gate_path,
                before_snapshot_path=before_path,
                after_snapshot_path=after_path,
                output_dir=root / "evidence",
            )

            self.assertEqual(report["status"], STATUS_UNRESOLVED)
            self.assertEqual(report["summary"]["counts"][CELL_MISMATCHED], 1)
            self.assertEqual(report["cells"][0]["after"]["price"], "275")

    def test_apply_evidence_cli_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path, gate_path, before_path, after_path = self.write_files(root)
            output_dir = root / "reports-private" / "apply-evidence"
            stdout = io.StringIO()
            stderr = io.StringIO()

            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(
                    [
                        "apply",
                        "--evidence-report",
                        "--plan",
                        str(plan_path),
                        "--gate-report",
                        str(gate_path),
                        "--before-snapshot",
                        str(before_path),
                        "--after-snapshot",
                        str(after_path),
                        "--output-dir",
                        str(output_dir),
                        "--format",
                        "json",
                    ]
                )

            self.assertEqual(code, 0, stderr.getvalue())
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["status"], STATUS_VERIFIED)
            self.assertEqual(payload["outputs"]["evidence_report_json"], str(output_dir / "apply-evidence-report.json"))


if __name__ == "__main__":
    unittest.main()

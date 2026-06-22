import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ratelette.approval_ledger import append_approval_entry, approval_entry_from_plan
from ratelette.cli import main
from ratelette.live_apply_gate import (
    CODE_MISSING_APPROVAL,
    LIVE_APPLY_GATE_SCHEMA,
    write_live_apply_gate_report,
)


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


class LiveApplyGateTests(unittest.TestCase):
    def write_gate_files(self, root: Path, *, approved: bool = True):
        plan_path = root / "plan.json"
        plan_path.write_text(json.dumps(PLAN), encoding="utf-8")

        ledger_path = root / "approvals.jsonl"
        if approved:
            append_approval_entry(
                ledger_path,
                approval_entry_from_plan(
                    PLAN,
                    approver="Example Owner",
                    decision="approved",
                    decided_at="2026-06-22T10:30:00Z",
                    evidence_refs=["approval-package:plan-1"],
                ),
            )
        else:
            ledger_path.write_text("", encoding="utf-8")

        safety_path = root / "safety.json"
        safety_path.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.plan_safety_report/v1",
                    "plan_id": "plan-1",
                    "status": "reviewable",
                    "approval_blocked": False,
                    "blocking_codes": [],
                    "summary": {"issues": 0},
                }
            ),
            encoding="utf-8",
        )

        (root / "ranges.csv").write_text(
            "listing_id,stay_date,currency,local_min,target,local_max,source,evidence_ref,evidence_observed_at,valid_from,valid_to,note\n"
            "demo-listing,2026-12-24,EUR,180,240,320,manual,range:1,2026-06-22T09:00:00Z,,,holiday\n",
            encoding="utf-8",
        )
        (root / "current-prices.csv").write_text(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,EUR,250,fixture,current:1,2026-06-22T10:00:00Z\n",
            encoding="utf-8",
        )
        manifest_path = root / "manifest.json"
        manifest_path.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.evidence_workspace/v1",
                    "listing_id": "demo-listing",
                    "property_id": "demo-property",
                    "files": {
                        "ranges": ["ranges.csv"],
                        "current_prices": ["current-prices.csv"],
                    },
                }
            ),
            encoding="utf-8",
        )
        return plan_path, ledger_path, safety_path, manifest_path

    def test_live_gate_report_ready_without_provider_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path, ledger_path, safety_path, manifest_path = self.write_gate_files(root)
            output_dir = root / "reports-private" / "live-gate"

            report = write_live_apply_gate_report(
                plan_path=plan_path,
                approval_ledger_path=ledger_path,
                safety_report_path=safety_path,
                evidence_manifest_path=manifest_path,
                output_dir=output_dir,
                provider="pricelabs",
                pms="channex",
                exact_listing="demo-listing",
                exact_dates=["2026-12-24"],
                after_snapshot_path="reports-private/apply/after-snapshot.json",
                generated_at="2026-06-22T10:45:00Z",
                reference_date="2026-06-23",
                max_evidence_age_days=5,
            )

            self.assertEqual(report["schema_version"], LIVE_APPLY_GATE_SCHEMA)
            self.assertTrue(report["live_apply_ready"])
            self.assertFalse(report["writes_enabled"])
            self.assertFalse(report["provider_writes_enabled"])
            self.assertEqual(report["approval"]["entry"]["approver"], "Example Owner")
            self.assertEqual(report["blocking_codes"], [])
            self.assertTrue((output_dir / "live-gate-report.json").is_file())
            self.assertTrue((output_dir / "live-gate.md").is_file())

    def test_live_gate_blocks_without_matching_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path, ledger_path, safety_path, manifest_path = self.write_gate_files(root, approved=False)

            report = write_live_apply_gate_report(
                plan_path=plan_path,
                approval_ledger_path=ledger_path,
                safety_report_path=safety_path,
                evidence_manifest_path=manifest_path,
                output_dir=root / "gate",
                provider="pricelabs",
                pms="channex",
                exact_listing="demo-listing",
                exact_dates=["2026-12-24"],
                after_snapshot_path="reports-private/apply/after-snapshot.json",
                reference_date="2026-06-23",
                max_evidence_age_days=5,
            )

            self.assertFalse(report["live_apply_ready"])
            self.assertIn(CODE_MISSING_APPROVAL, report["blocking_codes"])

    def test_apply_live_gate_cli_writes_local_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path, ledger_path, safety_path, manifest_path = self.write_gate_files(root)
            output_dir = root / "reports-private" / "live-gate"
            stdout = io.StringIO()
            stderr = io.StringIO()

            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(
                    [
                        "apply",
                        "--live-gate",
                        "--plan",
                        str(plan_path),
                        "--approval-ledger",
                        str(ledger_path),
                        "--safety-report",
                        str(safety_path),
                        "--evidence-manifest",
                        str(manifest_path),
                        "--output-dir",
                        str(output_dir),
                        "--provider",
                        "pricelabs",
                        "--pms",
                        "channex",
                        "--exact-listing",
                        "demo-listing",
                        "--exact-date",
                        "2026-12-24",
                        "--after-snapshot-path",
                        "reports-private/apply/after-snapshot.json",
                        "--reference-date",
                        "2026-06-23",
                        "--max-evidence-age-days",
                        "5",
                        "--format",
                        "json",
                    ]
                )

            self.assertEqual(code, 0, stderr.getvalue())
            payload = json.loads(stdout.getvalue())
            self.assertTrue(payload["live_apply_ready"])
            self.assertEqual(payload["outputs"]["gate_report_json"], str(output_dir / "live-gate-report.json"))


if __name__ == "__main__":
    unittest.main()

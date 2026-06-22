import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ratelette.cli import main


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(args)
        return code, stdout.getvalue()

    def write_evidence_bundle(self, root):
        (root / "ranges.csv").write_text(
            "listing_id,stay_date,currency,local_min,target,local_max,source,evidence_ref,evidence_observed_at,valid_from,valid_to,note\n"
            "demo-listing,2026-12-24,EUR,180,240,320,manual,review:1,2026-06-20T09:00:00Z,,,holiday\n",
            encoding="utf-8",
        )
        (root / "current-prices.csv").write_text(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,EUR,250,fixture,fixture:1,2026-06-20T10:00:00Z\n",
            encoding="utf-8",
        )
        (root / "airbnb-tips.csv").write_text(
            "date,price_tip,currency,captured_at,screenshot_ref,note\n"
            "2026-12-24,255,EUR,2026-06-20T11:00:00Z,screenshots/demo.png,inside range\n",
            encoding="utf-8",
        )
        manifest = {
            "schema_version": "ratelette.evidence_workspace/v1",
            "listing_id": "demo-listing",
            "property_id": "demo-property",
            "files": {
                "ranges": ["ranges.csv"],
                "current_prices": ["current-prices.csv"],
                "airbnb_tips": ["airbnb-tips.csv"],
            },
        }
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest_path

    def test_snapshot_is_read_only_json(self):
        code, output = self.run_cli("snapshot", "--listing", "demo-listing", "--format", "json")

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["command"], "snapshot")
        self.assertEqual(payload["mode"], "read-only")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["listing"], "demo-listing")

    def test_all_planned_commands_are_available(self):
        for command in ("snapshot", "analyze", "plan", "diff"):
            with self.subTest(command=command):
                code, output = self.run_cli(command)

                self.assertEqual(code, 0)
                self.assertIn(f"Ratelette {command}", output)
                self.assertIn("Writes enabled: no", output)

    def test_apply_command_does_not_exist(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            main(("apply",))

        self.assertNotEqual(raised.exception.code, 0)
        self.assertIn("invalid choice", stderr.getvalue())

    def test_analyze_evidence_manifest_summary_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["counts"]["ranges"], 1)
        self.assertFalse(payload["writes_enabled"])

    def test_analyze_evidence_manifest_price_comparison_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "price-comparison",
            )

        self.assertEqual(code, 0)
        self.assertIn("Ratelette price comparison", output)
        self.assertIn("ok", output)

    def test_analyze_evidence_manifest_airbnb_reconciliation_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "airbnb-reconciliation",
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["summary"]["counts"]["candidate-target"], 1)

    def test_analyze_evidence_manifest_trust_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "trust",
                "--reference-date",
                "2026-06-22",
                "--max-evidence-age-days",
                "7",
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.evidence_trust/v1")
        self.assertEqual(payload["status"], "reviewable")

    def test_plan_refuses_stale_current_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = self.write_evidence_bundle(root)
            stale_current = root / "current-prices.csv"
            stale_current.write_text(
                "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
                "demo-listing,2026-12-24,EUR,250,fixture,fixture:1,2026-05-01T10:00:00Z\n",
                encoding="utf-8",
            )

            stderr = io.StringIO()
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(
                    (
                        "plan",
                        "--evidence-manifest",
                        str(manifest_path),
                        "--reference-date",
                        "2026-06-22",
                        "--max-evidence-age-days",
                        "7",
                    )
                )

        self.assertEqual(code, 2)
        self.assertIn("stale-current-prices", stderr.getvalue())

    def test_plan_evidence_manifest_json_is_review_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "plan",
                "--evidence-manifest",
                str(manifest_path),
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.plan_envelope/v1")
        self.assertEqual(payload["mode"], "review-only")
        self.assertFalse(payload["writes_enabled"])

    def test_plan_evidence_manifest_review_report_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "plan",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "review",
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.plan_review_report/v1")
        self.assertIn("urgency", payload["summary"]["counts"])


if __name__ == "__main__":
    unittest.main()

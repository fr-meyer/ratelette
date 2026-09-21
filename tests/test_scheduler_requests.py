import json
import sys
import tempfile
import unittest
from pathlib import Path

from ratelette.scheduler_requests import (
    NOWISTAY_READ_ONLY_EXPORT_CONTRACT_SCHEMA,
    OPERATOR_SCHEDULER_REQUESTS_SCHEMA,
    build_operator_scheduler_request_package,
    render_operator_scheduler_request_text,
    validate_scheduler_readiness,
    write_operator_scheduler_request_package,
)


class SchedulerRequestTests(unittest.TestCase):
    def write_plan(self, path: Path, *, listing_id: str = "demo-listing") -> None:
        path.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.plan_envelope/v1",
                    "id": "plan-demo",
                    "created_at": "2026-06-22T10:00:00+09:00",
                    "mode": "review-only",
                    "writes_enabled": False,
                    "trusted_current_state": True,
                    "requires_human_approval": True,
                    "approval_status": "reviewable",
                    "approval_blockers": [],
                    "changes": [
                        {
                            "listing_id": listing_id,
                            "stay_date": "2026-12-01",
                            "currency": "EUR",
                            "before_price": "180",
                            "after_price": "170",
                            "delta": "-10",
                            "delta_percent": "-0.0556",
                            "reason": "synthetic",
                            "evidence_ref": "fixture",
                            "risk_flags": [],
                        }
                    ],
                    "approvals": [],
                }
            ),
            encoding="utf-8",
        )

    def build_package(self, root: Path):
        plan = root / "plan.json"
        self.write_plan(plan)
        return build_operator_scheduler_request_package(
            listing_id="demo-listing",
            property_id="demo-property",
            plan_path=plan,
            work_dir=root / "runs",
            output_dir=root / "scheduler",
            run_date="2026-06-22",
            observed_at="2026-06-22T10:00:00+09:00",
            generated_at="2026-06-22T10:00:00+09:00",
            post_write_at="2026-06-22T10:00:00+09:00",
            pms="channex",
            pricelabs_api_key_env="RATELETTE_TEST_PRICELABS_KEY",
        )

    def test_builds_openclaw_cron_request_drafts_without_installing_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload

        self.assertEqual(package["schema_version"], OPERATOR_SCHEDULER_REQUESTS_SCHEMA)
        self.assertFalse(package["writes_enabled"])
        self.assertFalse(package["provider_writes_enabled"])
        self.assertFalse(package["cron_install_enabled"])
        self.assertTrue(package["installable"])
        self.assertTrue(package["readiness"]["installable"])
        self.assertEqual(package["summary"]["draft_requests"], 4)
        self.assertEqual(package["summary"]["cron_jobs_created"], 0)
        self.assertEqual(package["summary"]["stale_delayed_checks_omitted"], 0)
        self.assertEqual(package["plan"]["target_count"], 1)
        self.assertEqual(package["plan"]["date_window"], {"start": "2026-12-01", "end": "2026-12-01"})

        daily_job = package["requests"]["daily_monitor"]["job"]
        self.assertEqual(daily_job["schedule"], {"kind": "cron", "expr": "15 9,21 * * *", "tz": "Asia/Seoul"})
        self.assertEqual(daily_job["sessionTarget"], "session:ratelette-sync-monitor")
        self.assertEqual(daily_job["payload"]["kind"], "agentTurn")
        self.assertNotIn("model", daily_job["payload"])

        delayed_jobs = [request["job"] for request in package["requests"]["delayed_checks"]]
        self.assertEqual([job["schedule"]["at"] for job in delayed_jobs], [
            "2026-06-22T10:30:00+09:00",
            "2026-06-22T12:00:00+09:00",
            "2026-06-23T09:00:00+09:00",
        ])
        self.assertTrue(all(job["deleteAfterRun"] for job in delayed_jobs))
        self.assertTrue(all(job["sessionTarget"] == "isolated" for job in delayed_jobs))

    def test_scheduler_steps_call_ratelette_cli_and_nowistay_read_only_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload

        steps = package["requests"]["daily_monitor"]["steps"]
        self.assertEqual(steps[0]["name"], "pricelabs-read-only-snapshot")
        self.assertEqual(steps[0]["command"][:5], ["env", steps[0]["command"][1], sys.executable, "-m", "ratelette.cli"])
        self.assertTrue(steps[0]["command"][1].startswith("PYTHONPATH="))
        self.assertIn("--pricelabs-live", steps[0]["command"])
        self.assertIn("--pricelabs-auth-profile", steps[0]["command"])
        self.assertIn("pricelabs:le-reubell", steps[0]["command"])
        self.assertIn("--pricelabs-auth-profiles-path", steps[0]["command"])
        self.assertIn("--openclaw-config-path", steps[0]["command"])
        self.assertEqual(steps[1]["name"], "nowistay-read-only-export")
        self.assertEqual(steps[1]["kind"], "openclaw-readonly-tool-contract")
        self.assertEqual(steps[1]["contract"]["schema_version"], NOWISTAY_READ_ONLY_EXPORT_CONTRACT_SCHEMA)
        self.assertFalse(steps[1]["contract"]["writes_enabled"])
        self.assertEqual(steps[1]["contract"]["required_operation"], "calendar.get")
        self.assertEqual(steps[1]["contract"]["required_mcp_tool"], "nowistay__get_calendar_ari")
        self.assertEqual(
            steps[1]["contract"]["tool_params"],
            {"property_id": "demo-property", "start_date": "2026-12-01", "end_date": "2026-12-01"},
        )
        self.assertEqual(steps[1]["command"][0], "node")
        self.assertTrue(Path(steps[1]["command"][1]).is_absolute())
        self.assertEqual(Path(steps[1]["command"][1]).name, "openclaw-nowistay-readonly-call.mjs")
        self.assertEqual(steps[1]["command"][2:4], ["tool", "get_calendar_ari"])
        self.assertEqual(json.loads(steps[1]["command"][4]), steps[1]["contract"]["tool_params"])
        self.assertEqual(steps[1]["command"][5], steps[1]["contract"]["output_path"])
        self.assertEqual(steps[1]["contract"]["output_path"], steps[1]["outputs"][0])
        self.assertEqual(
            steps[1]["contract"]["output_schema_hint"]["normalized_output_path"],
            package["requests"]["daily_monitor"]["expected_outputs"]["nowistay_state"],
        )
        self.assertEqual(steps[2]["name"], "nowistay-normalize-export")
        self.assertEqual(steps[2]["command"][:5], steps[0]["command"][:5])
        self.assertIn("--nowistay-export", steps[2]["command"])
        self.assertEqual(steps[3]["name"], "ratelette-check-sync")
        self.assertEqual(steps[3]["command"][:5], steps[0]["command"][:5])
        self.assertIn("--check-sync", steps[3]["command"])
        self.assertTrue(all(not step["provider_writes_enabled"] for step in steps))
        for step in (steps[0], steps[2], steps[3]):
            self.assertNotEqual(step["command"][0], "ratelette")
        contract_text = json.dumps(steps[1]["contract"], sort_keys=True)
        self.assertNotIn("update_calendar", contract_text)
        self.assertNotIn("set_rates", contract_text)

    def test_writes_package_request_files_and_markdown_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.build_package(root)
            package = write_operator_scheduler_request_package(result)

            self.assertTrue((root / "scheduler" / "scheduler-request-package.json").is_file())
            self.assertTrue((root / "scheduler" / "daily-monitor-cron-request.json").is_file())
            self.assertTrue((root / "scheduler" / "delayed-sync-check-30m-cron-request.json").is_file())
            self.assertTrue((root / "scheduler" / "delayed-sync-check-2h-cron-request.json").is_file())
            self.assertTrue((root / "scheduler" / "delayed-sync-check-next-morning-cron-request.json").is_file())
            self.assertTrue((root / "scheduler" / "scheduler-requests.md").is_file())
            self.assertIn("Cron install enabled: no", render_operator_scheduler_request_text(package))
            self.assertIn("Installable: yes", render_operator_scheduler_request_text(package))

            daily = json.loads((root / "scheduler" / "daily-monitor-cron-request.json").read_text(encoding="utf-8"))
            self.assertTrue(daily["installable"])
            self.assertFalse(daily["install_enabled"])
            self.assertFalse(daily["cron_job_created"])

    def test_omits_stale_delayed_checks_from_generated_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = root / "plan.json"
            self.write_plan(plan)
            package = build_operator_scheduler_request_package(
                listing_id="demo-listing",
                property_id="demo-property",
                plan_path=plan,
                work_dir=root / "runs",
                output_dir=root / "scheduler",
                run_date="2026-06-22",
                observed_at="2026-06-22T13:00:00+09:00",
                generated_at="2026-06-22T13:00:00+09:00",
                post_write_at="2026-06-22T10:00:00+09:00",
            ).payload

        delayed_jobs = [request["job"] for request in package["requests"]["delayed_checks"]]
        self.assertEqual([job["schedule"]["at"] for job in delayed_jobs], ["2026-06-23T09:00:00+09:00"])
        self.assertEqual(package["summary"]["stale_delayed_checks_omitted"], 2)
        self.assertTrue(package["installable"])

    def test_readiness_validator_rejects_stale_one_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload
        package["requests"]["delayed_checks"][0]["job"]["schedule"]["at"] = "2026-06-22T09:59:00+09:00"

        report = validate_scheduler_readiness(package, now="2026-06-22T10:00:00+09:00")

        self.assertFalse(report["installable"])
        self.assertIn("stale-one-shot", {issue["code"] for issue in report["issues"]})

    def test_readiness_validator_rejects_external_input_placeholders(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload
        package["requests"]["daily_monitor"]["steps"][1] = {
            "name": "nowistay-read-only-export",
            "kind": "external-read-only-input",
            "provider_writes_enabled": False,
        }

        report = validate_scheduler_readiness(package, now="2026-06-22T10:00:00+09:00")

        self.assertFalse(report["installable"])
        self.assertIn("external-input-placeholder", {issue["code"] for issue in report["issues"]})

    def test_readiness_validator_rejects_missing_readonly_helper_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload
        del package["requests"]["daily_monitor"]["steps"][1]["command"]

        report = validate_scheduler_readiness(package, now="2026-06-22T10:00:00+09:00")

        self.assertFalse(report["installable"])
        self.assertIn("missing-readonly-helper-command", {issue["code"] for issue in report["issues"]})

    def test_readiness_validator_rejects_bare_ratelette_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload
        package["requests"]["daily_monitor"]["steps"][0]["command"][0:5] = ["ratelette"]

        report = validate_scheduler_readiness(package, now="2026-06-22T10:00:00+09:00")

        self.assertFalse(report["installable"])
        self.assertIn("bare-ratelette-command", {issue["code"] for issue in report["issues"]})

    def test_readiness_validator_rejects_malformed_ratelette_commands_without_raising(self):
        malformed_commands = ("python3", {"0": "python3"}, 7, True, [1], [""])
        for command in malformed_commands:
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp:
                package = self.build_package(Path(tmp)).payload
                package["requests"]["daily_monitor"]["steps"][0]["command"] = command

                report = validate_scheduler_readiness(package, now="2026-06-22T10:00:00+09:00")

                self.assertFalse(report["installable"])
                self.assertIn("invalid-command", {issue["code"] for issue in report["issues"]})

    def test_readiness_validator_rejects_relative_readonly_helper_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = self.build_package(Path(tmp)).payload
        package["requests"]["daily_monitor"]["steps"][1]["command"][1] = "scripts/openclaw-nowistay-readonly-call.mjs"

        report = validate_scheduler_readiness(package, now="2026-06-22T10:00:00+09:00")

        self.assertFalse(report["installable"])
        self.assertIn("relative-readonly-helper-command", {issue["code"] for issue in report["issues"]})

    def test_non_plan_envelope_is_rejected_before_package_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = root / "plan.json"
            plan.write_text("{}", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "plan_envelope"):
                build_operator_scheduler_request_package(
                    listing_id="demo-listing",
                    property_id="demo-property",
                    plan_path=plan,
                    work_dir=root / "runs",
                    output_dir=root / "scheduler",
                    generated_at="2026-06-22T10:00:00+09:00",
                )

    def test_plan_listing_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = root / "plan.json"
            self.write_plan(plan, listing_id="other-listing")

            with self.assertRaisesRegex(ValueError, "listing mismatch"):
                build_operator_scheduler_request_package(
                    listing_id="demo-listing",
                    property_id="demo-property",
                    plan_path=plan,
                    work_dir=root / "runs",
                    output_dir=root / "scheduler",
                    generated_at="2026-06-22T10:00:00+09:00",
                )


if __name__ == "__main__":
    unittest.main()

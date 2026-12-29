import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "six-month-review-cron.py"
READONLY = ROOT / "scripts" / "six-month-review-readonly.sh"


class ReadonlyCronWrapperTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ranges = self.root / "date-price-bands-v4.csv"
        self.ranges.write_text(
            "date,proposed_local_min_eur,proposed_target_eur,proposed_high_eur\n"
            "2026-10-10,90,120,150\n", encoding="utf-8",
        )
        self.env = {
            "HOME": str(self.root),
            "PATH": os.defpath,
            "RATELETTE_RUN_ROOT": str(self.root),
            "RATELETTE_LISTING_ID": "demo",
            "RATELETTE_PROPERTY_ID": "987654",
            "RATELETTE_RANGES_FILE": str(self.ranges),
        }
        self.run_dir = self.root / "run"
        self.review_dir = self.run_dir / "review"
        self.review_dir.mkdir(parents=True)
        self.canary = self.run_dir / "provider-canary.json"
        self.review = self.review_dir / "review.json"
        self.approval = self.review_dir / "approval.json"
        self.markdown = self.review_dir / "review.md"
        self.whatsapp = self.review_dir / "review-whatsapp.txt"
        self.summary_file = self.run_dir / "summary.json"
        self.window = {"start": "2026-10-10", "end": "2027-04-10"}
        self.generated = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        observed = datetime.now(timezone.utc).isoformat()
        self.canary.write_text(json.dumps({
            "schema_version": "ratelette.provider_access_canary/v1",
            "status": "passed", "mode": "read-only",
            "writes_enabled": False, "provider_writes_enabled": False,
            "listing_id": "demo", "property_id": "987654", "pms": "channex",
            "exact_dates": [self.window["start"]], "observed_at": observed,
            "providers": {name: {"items": 1, "observed_at": observed}
                          for name in ("nowistay", "pricelabs")},
        }))
        self.review_summary = {"total_dates": 182, "approval_candidate_dates": 0}
        self.approval_summary = {"total_candidates": 0}
        self.review.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.six_month_review/v1",
                    "listing_id": "demo", "property_id": "987654", "pms": "channex",
                    "window": self.window, "generated_at": self.generated,
                    "mode": "read-only",
                    "writes_enabled": False,
                    "provider_writes_enabled": False,
                    "summary": self.review_summary,
                }
            ),
            encoding="utf-8",
        )
        self.approval.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.six_month_review_approval_package/v1",
                    "listing_id": "demo", "property_id": "987654", "pms": "channex",
                    "window": self.window, "generated_at": self.generated,
                    "mode": "review-only",
                    "writes_enabled": False,
                    "provider_writes_enabled": False,
                    "summary": self.approval_summary,
                }
            ),
            encoding="utf-8",
        )
        self.markdown.write_text("# Review\n", encoding="utf-8")
        self.whatsapp.write_text("*Ratelette — Six-month review*\nRead-only.\n", encoding="utf-8")
        self.write_summary()
        self.invoked = self.root / "invoked"
        self.fake = self.root / "fake-review.py"
        self.fake.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\n"
            f"Path({str(self.invoked)!r}).touch()\n"
            f"print(Path({str(self.summary_file)!r}).read_text())\n",
            encoding="utf-8",
        )
        self.fake.chmod(0o700)

    def write_summary(self, **changes):
        summary = {
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_canary_path": str(self.canary),
            "window": self.window,
            "pms": "channex",
            "review_path": str(self.review),
            "approval_package_path": str(self.approval),
            "markdown_path": str(self.markdown),
            "whatsapp_summary_path": str(self.whatsapp),
            "review_summary": self.review_summary,
            "approval_summary": self.approval_summary,
        }
        summary.update(changes)
        self.summary_file.write_text(json.dumps(summary), encoding="utf-8")

    def run_wrapper(self, *, timeout_seconds=840, env=None):
        return subprocess.run(
            [
                sys.executable,
                str(WRAPPER),
                "--review-script",
                str(self.fake),
                "--timeout-seconds",
                str(timeout_seconds),
            ],
            env=self.env if env is None else env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def run_readonly(self, env):
        # Stub the clock and stop at the first module invocation, before any provider code.
        stub = self.root / "python3"
        stub.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            f"Path({str(self.invoked)!r}).write_text(json.dumps(sys.argv[1:]))\n"
            "if sys.argv[1:] == ['-']:\n"
            "    print('2026-10-10 2027-04-10 2026-10-10T10:00:00+09:00 demo-run')\n"
            "else:\n"
            "    sys.exit(78)\n",
            encoding="utf-8",
        )
        stub.chmod(0o700)
        return subprocess.run(
            [str(READONLY)],
            env={**env, "PATH": f"{self.root}{os.pathsep}{os.defpath}"},
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_missing_configuration_stops_both_entry_points_before_traffic(self):
        empty = self.root / "empty.csv"
        empty.touch()
        for key, value in (
            ("RATELETTE_LISTING_ID", None),
            ("RATELETTE_PROPERTY_ID", None),
            ("RATELETTE_LISTING_ID", "  "),
            ("RATELETTE_PROPERTY_ID", " "),
            ("RATELETTE_PROPERTY_ID", "demo-property"),
            ("RATELETTE_PROPERTY_ID", "0"),
            ("RATELETTE_PROPERTY_ID", "00012"),
            ("RATELETTE_PROPERTY_ID", "+12"),
            ("RATELETTE_PROPERTY_ID", "１２"),
            ("RATELETTE_RANGES_FILE", None),
            ("RATELETTE_RANGES_FILE", str(empty)),
            ("RATELETTE_RANGES_FILE", str(self.root / "absent.csv")),
            ("RATELETTE_EVIDENCE_DIR", str(self.root / "absent")),
        ):
            with self.subTest(key=key, value=value):
                env = self.env.copy()
                if value is None:
                    del env[key]
                else:
                    env[key] = value
                cron = self.run_wrapper(env=env)
                self.assertEqual(cron.returncode, 1)
                self.assertIn("invalid review configuration", cron.stdout)
                self.assertNotIn(str(self.root), cron.stdout + cron.stderr)
                self.assertFalse(self.invoked.exists())
                direct = self.run_readonly(env)
                self.assertEqual(direct.returncode, 2, direct.stderr)
                self.assertFalse(self.invoked.exists())

    def test_evidence_directory_can_supply_the_ranges_file(self):
        env = {**self.env, "RATELETTE_EVIDENCE_DIR": str(self.root)}
        del env["RATELETTE_RANGES_FILE"]
        result = self.run_wrapper(env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        direct = self.run_readonly(env)
        self.assertEqual(direct.returncode, 78, direct.stderr)
        args = json.loads(self.invoked.read_text())
        self.assertEqual(args[:2], ["-m", "ratelette.provider_canary"])
        self.assertEqual(args[args.index("--pricelabs-auth-profile") + 1], "pricelabs:default")
        self.assertNotIn("--pricelabs-api-key-file", args)

    def test_explicit_scope_and_profile_reach_only_the_canary_on_failure(self):
        env = {
            **self.env,
            "RATELETTE_LISTING_ID": "demo-listing-b",
            "RATELETTE_PROPERTY_ID": "987655",
            "RATELETTE_PMS": "demo-pms",
            "PRICELABS_AUTH_PROFILE": "pricelabs:example",
        }
        result = self.run_readonly(env)
        self.assertEqual(result.returncode, 78, result.stderr)
        args = json.loads(self.invoked.read_text())
        self.assertEqual(args[:2], ["-m", "ratelette.provider_canary"])
        for flag, variable in (
            ("--listing", "RATELETTE_LISTING_ID"),
            ("--property-id", "RATELETTE_PROPERTY_ID"),
            ("--pms", "RATELETTE_PMS"),
            ("--pricelabs-auth-profile", "PRICELABS_AUTH_PROFILE"),
        ):
            self.assertEqual(args[args.index(flag) + 1], env[variable])
        self.assertFalse(list(self.root.glob("six-month-review-*")))

    def test_consistent_artifacts_for_another_configured_scope_are_rejected(self):
        for key in ("RATELETTE_LISTING_ID", "RATELETTE_PROPERTY_ID", "RATELETTE_PMS"):
            with self.subTest(key=key):
                other = "987655" if key == "RATELETTE_PROPERTY_ID" else "other"
                result = self.run_wrapper(env={**self.env, key: other})
                self.assertEqual(result.returncode, 1)
                self.assertIn("safety or artifact verification", result.stdout)
                self.assertNotIn("Read-only.", result.stdout)

    def test_child_receives_the_same_absolute_run_root_checked_by_cron(self):
        received = self.root / "child-root"
        with self.fake.open("a", encoding="utf-8") as script:
            script.write(
                "import os\n"
                f"Path({str(received)!r}).write_text(os.environ['RATELETTE_RUN_ROOT'])\n"
            )
        relative = os.path.relpath(self.root)
        result = self.run_wrapper(env={**self.env, "RATELETTE_RUN_ROOT": relative})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(received.read_text(), str(self.root.resolve()))

    def test_success_emits_only_checked_whatsapp_summary(self):
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            "*Ratelette — Six-month review*\nRead-only.",
        )

    def test_script_failure_is_nonzero_and_does_not_echo_provider_output(self):
        self.fake.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "print('private provider payload')\n"
            "print('private error', file=sys.stderr)\n"
            "sys.exit(7)\n",
            encoding="utf-8",
        )
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("exited 7", result.stdout)
        self.assertNotIn("private", result.stdout + result.stderr)

    def test_timeout_terminates_spawned_descendant(self):
        sentinel = self.root / "descendant-survived"
        descendant = (
            "import time; from pathlib import Path; "
            f"time.sleep(2); Path({str(sentinel)!r}).write_text('survived')"
        )
        self.fake.write_text(
            f"#!{sys.executable}\n"
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {descendant!r}])\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        result = self.run_wrapper(timeout_seconds=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn("timed out", result.stdout)
        time.sleep(2.2)
        self.assertFalse(sentinel.exists())

    def test_canary_failure_has_distinct_safe_scheduler_error(self):
        self.fake.write_text(
            f"#!{sys.executable}\nimport sys\n"
            "print('private access token')\nsys.exit(78)\n",
            encoding="utf-8",
        )
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("provider access check failed", result.stdout)
        self.assertNotIn("private", result.stdout + result.stderr)

    def test_missing_or_stale_canary_cannot_certify_report(self):
        baseline = self.canary.read_bytes()
        self.canary.unlink()
        self.assertEqual(self.run_wrapper().returncode, 1)
        self.canary.write_bytes(baseline)
        value = json.loads(baseline)
        value["observed_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.canary.write_text(json.dumps(value))
        self.assertEqual(self.run_wrapper().returncode, 1)

    def test_wrong_canary_scope_date_or_controls_cannot_certify_report(self):
        original = json.loads(self.canary.read_text())
        for change in (
            {"listing_id": "other"}, {"property_id": "other"},
            {"exact_dates": ["2026-10-11"]}, {"provider_writes_enabled": True},
            {"providers": {"nowistay": {"items": 1}}},
        ):
            with self.subTest(change=change):
                self.canary.write_text(json.dumps({**original, **change}))
                self.assertEqual(self.run_wrapper().returncode, 1)

    def test_missing_or_mismatched_pms_cannot_certify_report(self):
        artifacts = (self.canary, self.review, self.approval, self.summary_file)
        baselines = {path: json.loads(path.read_text()) for path in artifacts}
        for path in artifacts:
            for value in (None, "", " ", "other-pms"):
                with self.subTest(artifact=path.name, pms=value):
                    changed = {**baselines[path], "pms": value}
                    if value is None:
                        del changed["pms"]
                    path.write_text(json.dumps(changed))
                    result = self.run_wrapper()
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("URGENT", result.stdout)
                    self.assertNotIn("Read-only.", result.stdout)
                path.write_text(json.dumps(baselines[path]))

    def test_proof_from_another_run_is_rejected(self):
        other = self.root / "other"
        other.mkdir()
        proof = other / "provider-canary.json"
        proof.write_bytes(self.canary.read_bytes())
        self.write_summary(provider_canary_path=str(proof))
        self.assertEqual(self.run_wrapper().returncode, 1)

    def test_missing_artifact_is_nonzero(self):
        self.whatsapp.unlink()
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("URGENT", result.stdout)

    def test_unsafe_summary_or_artifact_is_nonzero(self):
        self.write_summary(provider_writes_enabled=True)
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 1)
        self.write_summary()
        review = json.loads(self.review.read_text(encoding="utf-8"))
        review["writes_enabled"] = True
        self.review.write_text(json.dumps(review), encoding="utf-8")
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 1)

    def test_artifact_outside_run_root_is_rejected(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        outside = Path(other.name) / "outside-ratelette-whatsapp.txt"
        outside.write_text("outside", encoding="utf-8")
        self.write_summary(whatsapp_summary_path=str(outside))
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "le-reubell-six-month-review-cron.py"


class ReadonlyCronWrapperTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.review = self.root / "review.json"
        self.approval = self.root / "approval.json"
        self.markdown = self.root / "review.md"
        self.whatsapp = self.root / "review-whatsapp.txt"
        self.summary_file = self.root / "summary.json"
        self.review_summary = {"total_dates": 182, "approval_candidate_dates": 0}
        self.approval_summary = {"total_candidates": 0}
        self.review.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.six_month_review/v1",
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
                    "mode": "review-only",
                    "writes_enabled": False,
                    "provider_writes_enabled": False,
                    "summary": self.approval_summary,
                }
            ),
            encoding="utf-8",
        )
        self.markdown.write_text("# Review\n", encoding="utf-8")
        self.whatsapp.write_text("*Ratelette — Le Reubell review*\nRead-only.\n", encoding="utf-8")
        self.write_summary()
        self.fake = self.root / "fake-review.py"
        self.fake.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\n"
            f"print(Path({str(self.summary_file)!r}).read_text())\n",
            encoding="utf-8",
        )
        self.fake.chmod(0o700)

    def write_summary(self, **changes):
        summary = {
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "review_path": str(self.review),
            "approval_package_path": str(self.approval),
            "markdown_path": str(self.markdown),
            "whatsapp_summary_path": str(self.whatsapp),
            "review_summary": self.review_summary,
            "approval_summary": self.approval_summary,
        }
        summary.update(changes)
        self.summary_file.write_text(json.dumps(summary), encoding="utf-8")

    def run_wrapper(self, *, timeout_seconds=840):
        return subprocess.run(
            [
                str(WRAPPER),
                "--review-script",
                str(self.fake),
                "--timeout-seconds",
                str(timeout_seconds),
            ],
            env={**os.environ, "RATELETTE_RUN_ROOT": str(self.root)},
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_success_emits_only_checked_whatsapp_summary(self):
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            "*Ratelette — Le Reubell review*\nRead-only.",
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

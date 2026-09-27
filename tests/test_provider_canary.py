import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ratelette.live_preflight_reader import LivePreflightReadError
from ratelette.provider_canary import build_provider_canary, main

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-10-10"


class Reader:
    def __init__(self):
        self.calls = []
        now = datetime.now(timezone.utc).isoformat()
        self.states = [
            {"listing_id": "demo", "property_id": "987654", "observed_at": now,
             "errors": [], "items": [{"stay_date": DAY, "currency": "EUR"}]}
            for _ in range(2)
        ]

    def read_current_state(self, **kwargs):
        self.calls.append(kwargs)
        return self.states


class ProviderCanaryTests(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.args = dict(listing_id="demo", property_id="987654", pms="channex", stay_date=DAY)

    def test_proof_has_exact_scope_without_private_payloads(self):
        result = build_provider_canary(self.reader, **self.args)
        self.assertEqual(self.reader.calls, [dict(pms="channex", listing_id="demo", exact_dates=[DAY])])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(set(result["providers"]), {"nowistay", "pricelabs"})
        self.assertFalse(result["writes_enabled"])
        self.assertFalse(result["provider_writes_enabled"])
        self.assertNotIn("items", result)
        self.assertNotIn("current_prices", json.dumps(result))
        self.assertNotIn("snapshot", json.dumps(result))

    def test_wrong_scope_date_currency_or_coverage_is_rejected(self):
        for change in (
            {"listing_id": "other"}, {"property_id": "other"}, {"errors": [{"message": "private"}]},
            {"items": []}, {"items": [{"stay_date": "2026-10-11", "currency": "EUR"}]},
            {"items": [{"stay_date": DAY, "currency": "USD"}]},
        ):
            for provider in (0, 1):
                with self.subTest(change=change, provider=provider):
                    reader = Reader()
                    reader.states[provider].update(change)
                    with self.assertRaises(ValueError):
                        build_provider_canary(reader, **self.args)

    def test_pricelabs_missing_or_null_currency_creates_no_proof(self):
        import io
        for missing in (True, False):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                reader = Reader()
                item = reader.states[1]["items"][0]
                if missing:
                    del item["currency"]
                else:
                    item["currency"] = None
                with self.assertRaises(ValueError):
                    build_provider_canary(reader, **self.args)
                output = Path(directory) / "proof.json"
                stderr = io.StringIO()
                with patch("ratelette.provider_canary.resolve_pricelabs_snapshot_credential", return_value="fake"), \
                     patch("ratelette.provider_canary.GcpLivePreflightReader", return_value=reader), \
                     patch("sys.stderr", stderr):
                    self.assertEqual(main(self.cli_args(output)), 78)
                self.assertFalse(output.exists())
                self.assertIn("review generation stopped", stderr.getvalue())

    def test_availability_only_nowistay_row_may_omit_currency(self):
        self.reader.states[0]["items"][0] = {"stay_date": DAY, "available": True}
        self.assertEqual(build_provider_canary(self.reader, **self.args)["status"], "passed")

    def test_invalid_configured_currency_cannot_bypass_price_currency_check(self):
        for currency in (None, "", "eur", "EU", " EUR", "ΣΣΣ"):
            with self.subTest(currency=currency), self.assertRaises(ValueError):
                build_provider_canary(self.reader, **self.args, currency=currency)
        self.assertEqual(self.reader.calls, [])

    def test_stale_or_future_provider_observation_is_rejected(self):
        for offset in (-360, 60):
            reader = Reader()
            reader.states[0]["observed_at"] = (
                datetime.now(timezone.utc) + timedelta(seconds=offset)
            ).isoformat()
            with self.assertRaises(ValueError):
                build_provider_canary(reader, **self.args)

    def cli_args(self, output):
        return ["--listing", "demo", "--property-id", "987654", "--pms", "channex",
                "--stay-date", DAY, "--output", str(output)]

    def test_failed_provider_creates_no_proof_and_redacts_detail(self):
        import io
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "proof.json"
            stderr = io.StringIO()
            with patch("ratelette.provider_canary.resolve_pricelabs_snapshot_credential", return_value="fake"), \
                 patch("ratelette.provider_canary.GcpLivePreflightReader") as reader, \
                 patch("sys.stderr", stderr):
                reader.return_value.read_current_state.side_effect = LivePreflightReadError("private token")
                self.assertEqual(main(self.cli_args(output)), 78)
            self.assertFalse(output.exists())
            self.assertNotIn("private token", stderr.getvalue())

    def test_success_writes_private_proof_and_refuses_existing_file_or_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "proof.json"
            with patch("ratelette.provider_canary.resolve_pricelabs_snapshot_credential", return_value="fake"), \
                 patch("ratelette.provider_canary.GcpLivePreflightReader", return_value=self.reader):
                self.assertEqual(main(self.cli_args(output)), 0)
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
                original = output.read_bytes()
                self.assertEqual(main(self.cli_args(output)), 78)
                self.assertEqual(output.read_bytes(), original)
                link = Path(directory) / "link.json"
                link.symlink_to(output)
                self.assertEqual(main(self.cli_args(link)), 78)
                self.assertEqual(output.read_bytes(), original)

    def test_full_review_uses_scoped_alias_despite_broader_caller_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src/ratelette"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("")
            (package / "provider_canary.py").write_text("raise SystemExit(0)\n")
            (package / "cli.py").write_text("print('{}')\n")
            ranges = root / "ranges.csv"
            ranges.write_text("synthetic fixture\n")
            marker = root / "alias-was-scoped"
            binary_dir = root / "bin"
            binary_dir.mkdir()
            node = binary_dir / "node"
            node.write_text(
                "#!/usr/bin/env python3\nimport os\nfrom pathlib import Path\n"
                "if os.environ.get('RATELETTE_NOWISTAY_MCP_SERVER') == 'ratelette-nowistay-readonly':\n"
                f"    Path({str(marker)!r}).write_text('verified')\n"
                "raise SystemExit(2)\n"
            )
            node.chmod(0o700)
            result = subprocess.run(
                ["bash", str(ROOT / "scripts/six-month-review-readonly.sh")],
                env={**os.environ, "RATELETTE_REPO_ROOT": str(root),
                     "RATELETTE_LISTING_ID": "example-lodge", "RATELETTE_PROPERTY_ID": "987654",
                     "RATELETTE_RANGES_FILE": str(ranges), "RATELETTE_RUN_ROOT": str(root / "runs"),
                     "RATELETTE_NOWISTAY_MCP_SERVER": "broader-legacy-alias",
                     "PATH": str(binary_dir) + os.pathsep + os.environ["PATH"]},
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertTrue(marker.exists())

    def test_shell_stops_before_review_and_preserves_checkpoint_when_canary_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src/ratelette"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("")
            (package / "provider_canary.py").write_text("raise SystemExit(78)\n")
            marker = root / "review-was-called"
            (package / "cli.py").write_text(
                "from pathlib import Path\n"
                f"Path({str(marker)!r}).write_text('unexpected')\n"
            )
            ranges = root / "ranges.csv"
            ranges.write_text("synthetic fixture\n")
            checkpoint = root / "checkpoint.json"
            checkpoint.write_text('{"last_success":"unchanged"}')
            original = checkpoint.read_bytes()
            run_root = root / "runs"
            result = subprocess.run(
                ["bash", str(ROOT / "scripts/six-month-review-readonly.sh")],
                env={**os.environ, "RATELETTE_REPO_ROOT": str(root),
                     "RATELETTE_LISTING_ID": "example-lodge", "RATELETTE_PROPERTY_ID": "987654",
                     "RATELETTE_RANGES_FILE": str(ranges), "RATELETTE_RUN_ROOT": str(run_root)},
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 78, result.stderr)
            self.assertFalse(marker.exists())
            self.assertEqual(checkpoint.read_bytes(), original)
            self.assertEqual(list(run_root.rglob("six-month-review.json")), [])


if __name__ == "__main__":
    unittest.main()

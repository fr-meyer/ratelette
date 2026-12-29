import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ratelette.approval_ledger import approval_entry_from_plan
from ratelette.cli import (
    main,
    resolve_private_value,
    write_new_private_text_file,
    write_new_private_text_files,
)
from ratelette.provider_contracts import NOWISTAY_REFRESH_CONTRACT
from ratelette.provider_preflight import check_provider_preflight


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(args)
        return code, stdout.getvalue()

    def run_cli_with_stderr(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(args)
        return code, stdout.getvalue(), stderr.getvalue()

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
        (root / "booking-history.csv").write_text(
            "listing_id,stay_date,occupancy_status,currency,adr,revenue,nights,source,evidence_ref,observed_at,channel,booking_ref,note\n"
            "demo-listing,2026-12-24,booked,EUR,240,,1,fixture,history:1,2026-06-20T12:00:00Z,airbnb,booking-1,holiday\n"
            "demo-listing,2026-12-25,available,EUR,,,1,fixture,history:1,2026-06-20T12:00:00Z,,,\n",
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
                "booking_history": ["booking-history.csv"],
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

    def test_snapshot_nowistay_input_writes_normalized_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_path = root / "nowistay.json"
            current_prices_path = root / "current-prices.csv"
            state_path = root / "nowistay-state.json"
            input_path.write_text(
                json.dumps(
                    {
                        "calendar_ari": {
                            "days": [
                                {
                                    "date": "2026-12-01",
                                    "rate": 180,
                                    "currency": "EUR",
                                    "min_stay": 2,
                                    "available": True,
                                }
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )

            code, output = self.run_cli(
                "snapshot",
                "--listing",
                "demo-listing",
                "--property-id",
                "demo-property",
                "--nowistay-input",
                str(input_path),
                "--observed-at",
                "2026-06-22T10:00:00Z",
                "--output-current-prices",
                str(current_prices_path),
                "--output-state",
                str(state_path),
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.nowistay.current_state/v1")
            self.assertFalse(payload["writes_enabled"])
            self.assertEqual(payload["summary"]["current_prices"], 1)
            self.assertIn("demo-listing,2026-12-01,EUR,180", current_prices_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["summary"]["items"], 1)

    def test_snapshot_deprecated_nowistay_cli_alias_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_path = root / "nowistay.json"
            state_path = root / "nowistay-state.json"
            input_path.write_text(
                json.dumps(
                    {
                        "calendar_ari": {
                            "days": [
                                {
                                    "date": "2026-12-01",
                                    "rate": 180,
                                    "currency": "EUR",
                                    "min_stay": 2,
                                    "available": True,
                                }
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )

            code, output = self.run_cli(
                "snapshot",
                "--listing",
                "demo-listing",
                "--nowistay-export",
                str(input_path),
                "--observed-at",
                "2026-06-22T10:00:00Z",
                "--output-state",
                str(state_path),
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.nowistay.current_state/v1")
            self.assertEqual(payload["summary"]["current_prices"], 1)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["summary"]["items"], 1)

    def test_snapshot_nowistay_live_uses_rest_credentials_and_writes_private_outputs(self):
        captured = {}

        class FakeNowistayClient:
            def __init__(self, credentials, *, allowed_property_ids):
                captured["client_id"] = credentials.client_id
                captured["client_secret"] = credentials.client_secret
                captured["properties"] = allowed_property_ids
                self.receipts = []

            def calendar(self, *, property_id, window):
                captured["request"] = (property_id, window.start, window.end)
                self.receipts.append({
                    "method": "GET",
                    "route": "/public/v1/properties/987654/calendar",
                    "query": {"from": window.start, "to": window.end},
                    "status": 200,
                    "started_at": "2026-06-22T10:00:00+00:00",
                    "completed_at": "2026-06-22T10:00:01+00:00",
                    "response_sha256": "a" * 64,
                })
                return {
                    "propertyId": int(property_id),
                    "from": window.start,
                    "to": window.end,
                    "currency": "EUR",
                    "days": [{
                        "date": window.start,
                        "availability": 1,
                        "rate": 180,
                        "minStay": 2,
                        "maxStay": 30,
                        "stopSell": False,
                        "closedToArrival": False,
                        "closedToDeparture": False,
                        "restricted": False,
                        "restrictionReasons": [],
                    }],
                }

            def calendar_receipts(self):
                return list(self.receipts)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            current_prices_path = root / "current-prices.csv"
            state_path = root / "nowistay-state.json"
            with patch.dict(
                os.environ,
                {
                    "RATELETTE_TEST_NOWISTAY_ID": "client-id",
                    "RATELETTE_TEST_NOWISTAY_SECRET": "client-secret",
                },
                clear=True,
            ), patch("ratelette.cli.NowistayClient", FakeNowistayClient):
                code, output = self.run_cli(
                    "snapshot",
                    "--nowistay-live",
                    "--listing", "demo-listing",
                    "--property-id", "987654",
                    "--start-date", "2026-12-01",
                    "--end-date", "2026-12-01",
                    "--observed-at", "2026-06-22T10:00:00Z",
                    "--nowistay-client-id-env", "RATELETTE_TEST_NOWISTAY_ID",
                    "--nowistay-client-secret-env", "RATELETTE_TEST_NOWISTAY_SECRET",
                    "--output-current-prices", str(current_prices_path),
                    "--output-state", str(state_path),
                    "--format", "json",
                )

            self.assertEqual(code, 0)
            self.assertEqual(captured["client_id"], "client-id")
            self.assertEqual(captured["client_secret"], "client-secret")
            self.assertEqual(captured["properties"], {987654})
            self.assertEqual(captured["request"], ("987654", "2026-12-01", "2026-12-01"))
            self.assertNotIn("client-id", output)
            self.assertNotIn("client-secret", output)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.nowistay.current_state/v1")
            self.assertFalse(payload["writes_enabled"])
            self.assertEqual(payload["provider_contract"]["provider"], "nowistay")
            self.assertEqual(
                payload["provider_contract"]["allowed_routes"],
                [
                    "GET /public/v1/properties/{property_id}/calendar",
                    "POST /public/oauth/token",
                ],
            )
            self.assertEqual(payload["observed_at"], "2026-06-22T10:00:01+00:00")
            self.assertEqual(payload["items"][0]["min_stay"], 2)
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            state_text = state_path.read_text(encoding="utf-8")
            self.assertNotIn("client-secret", state_text)
            self.assertIn("nowistay-public-rest", state_text)
            state = json.loads(state_text)
            self.assertNotIn("snapshot", state)
            self.assertEqual(payload["provider_contract"], state["provider_contract"])
            self.assertEqual(state["receipts"][0]["response_sha256"], "a" * 64)
            self.assertEqual(state["items"][0]["price"], "180")
            self.assertIn("demo-listing,2026-12-01,EUR,180", current_prices_path.read_text(encoding="utf-8"))

    def test_private_output_refuses_final_symlink_to_nonexistent_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            redirected_target = root / "redirected-provider-state.json"
            output_link = root / "nowistay-state.json"
            output_link.symlink_to(redirected_target)

            with self.assertRaises(OSError):
                write_new_private_text_file(output_link, "private provider state")

            self.assertTrue(output_link.is_symlink())
            self.assertFalse(redirected_target.exists())

    def test_private_output_forces_exact_mode_under_restrictive_umask(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "nowistay-state.json"
            previous_umask = os.umask(0o777)
            try:
                write_new_private_text_file(output, "private provider state")
            finally:
                os.umask(previous_umask)

            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertEqual(output.read_text(encoding="utf-8"), "private provider state")

    def test_private_output_set_rolls_back_when_second_output_collides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "current-prices.csv"
            second = root / "nowistay-state.json"
            second.write_text("preserve", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                write_new_private_text_files(
                    [(first, "new prices\n"), (second, "new state\n")]
                )

            self.assertFalse(first.exists())
            self.assertEqual(second.read_text(encoding="utf-8"), "preserve")

    def test_nowistay_private_file_credentials_require_owner_private_regular_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            private_file = root / "credential"
            private_file.write_text("private-value\n", encoding="utf-8")
            private_file.chmod(0o600)
            stderr = io.StringIO()
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    resolve_private_value(
                        label="Nowistay client secret",
                        env_name="RATELETTE_TEST_MISSING_PRIVATE_VALUE",
                        file_path=str(private_file),
                        stderr=stderr,
                    ),
                    "private-value",
                )

            private_file.chmod(0o644)
            stderr = io.StringIO()
            self.assertIsNone(
                resolve_private_value(
                    label="Nowistay client secret",
                    env_name="RATELETTE_TEST_MISSING_PRIVATE_VALUE",
                    file_path=str(private_file),
                    stderr=stderr,
                )
            )
            self.assertNotIn("private-value", stderr.getvalue())
            self.assertNotIn(str(private_file), stderr.getvalue())

            private_file.chmod(0o600)
            link = root / "credential-link"
            link.symlink_to(private_file)
            stderr = io.StringIO()
            self.assertIsNone(
                resolve_private_value(
                    label="Nowistay client secret",
                    env_name="RATELETTE_TEST_MISSING_PRIVATE_VALUE",
                    file_path=str(link),
                    stderr=stderr,
                )
            )
            self.assertNotIn(str(link), stderr.getvalue())

    def test_snapshot_nowistay_live_requires_scope_and_credentials(self):
        code, _output, stderr = self.run_cli_with_stderr("snapshot", "--nowistay-live")
        self.assertEqual(code, 2)
        for option in ("--listing", "--property-id", "--start-date", "--end-date"):
            self.assertIn(option, stderr)

        with patch.dict(os.environ, {}, clear=True):
            code, _output, stderr = self.run_cli_with_stderr(
                "snapshot", "--nowistay-live",
                "--listing", "demo-listing", "--property-id", "987654",
                "--start-date", "2026-12-01", "--end-date", "2026-12-01",
                "--nowistay-client-id-env", "MISSING_ID",
                "--nowistay-client-secret-env", "MISSING_SECRET",
            )
        self.assertEqual(code, 2)
        self.assertIn("missing Nowistay client ID env var", stderr)
        self.assertIn("missing Nowistay client secret env var", stderr)

    def test_snapshot_nowistay_live_refuses_existing_output_before_provider_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            state_path.write_text("preserve", encoding="utf-8")
            with patch.dict(
                os.environ,
                {
                    "RATELETTE_TEST_NOWISTAY_ID": "client-id",
                    "RATELETTE_TEST_NOWISTAY_SECRET": "client-secret",
                },
                clear=True,
            ), patch(
                "ratelette.cli.NowistayClient",
                side_effect=AssertionError("provider request must not start"),
            ):
                code, _output, stderr = self.run_cli_with_stderr(
                    "snapshot", "--nowistay-live",
                    "--listing", "demo-listing", "--property-id", "987654",
                    "--start-date", "2026-12-01", "--end-date", "2026-12-01",
                    "--nowistay-client-id-env", "RATELETTE_TEST_NOWISTAY_ID",
                    "--nowistay-client-secret-env", "RATELETTE_TEST_NOWISTAY_SECRET",
                    "--output-state", str(state_path),
                )
            self.assertEqual(code, 2)
            self.assertIn("private output already exists", stderr)
            self.assertEqual(state_path.read_text(encoding="utf-8"), "preserve")

    def test_snapshot_nowistay_input_requires_listing_and_observed_at(self):
        code, _output, stderr = self.run_cli_with_stderr(
            "snapshot",
            "--nowistay-input",
            "nowistay.json",
        )

        self.assertEqual(code, 2)
        self.assertIn("--listing", stderr)
        self.assertIn("--observed-at", stderr)

    def test_snapshot_nowistay_input_reports_bad_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "nowistay.json"
            input_path.write_text(
                json.dumps({"days": [{"date": "not-a-date", "rate": 180}]}),
                encoding="utf-8",
            )

            code, _output, stderr = self.run_cli_with_stderr(
                "snapshot",
                "--listing",
                "demo-listing",
                "--nowistay-input",
                str(input_path),
                "--observed-at",
                "2026-06-22T10:00:00Z",
            )

        self.assertEqual(code, 2)
        self.assertIn("normalization failed", stderr)
        self.assertIn("row 1", stderr)

    def test_snapshot_rejects_multiple_provider_inputs(self):
        code, _output, stderr = self.run_cli_with_stderr(
            "snapshot",
            "--listing",
            "demo-listing",
            "--nowistay-input",
            "nowistay.json",
            "--pricelabs-live",
        )

        self.assertEqual(code, 2)
        self.assertIn("choose only one provider input", stderr)

    def test_snapshot_airbnb_capture_workflow_writes_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            template_path = root / "airbnb-tips.csv"
            state_path = root / "airbnb-capture.json"

            code, output = self.run_cli(
                "snapshot",
                "--airbnb-capture-workflow",
                "--listing",
                "demo-listing",
                "--property-id",
                "demo-property",
                "--observed-at",
                "2026-06-22T10:00:00Z",
                "--start-date",
                "2026-12-24",
                "--end-date",
                "2026-12-25",
                "--screenshot-prefix",
                "screenshots/demo",
                "--output-airbnb-template",
                str(template_path),
                "--output-state",
                str(state_path),
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.airbnb.capture_workflow/v1")
            self.assertFalse(payload["writes_enabled"])
            self.assertEqual(payload["summary"]["dates"], 2)
            self.assertIn("2026-12-24,,EUR,2026-06-22T10:00:00+00:00,screenshots/demo/2026-12-24.png", template_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertFalse(state["capture_rules"]["browser_automation_enabled"])

    def test_snapshot_airbnb_capture_workflow_requires_listing_observed_at_and_dates(self):
        code, _output, stderr = self.run_cli_with_stderr("snapshot", "--airbnb-capture-workflow")

        self.assertEqual(code, 2)
        self.assertIn("--listing", stderr)
        self.assertIn("--observed-at", stderr)

        code, _output, stderr = self.run_cli_with_stderr(
            "snapshot",
            "--airbnb-capture-workflow",
            "--listing",
            "demo-listing",
            "--observed-at",
            "2026-06-22T10:00:00Z",
        )

        self.assertEqual(code, 2)
        self.assertIn("at least one --date", stderr)

    def test_snapshot_pricelabs_live_writes_normalized_outputs(self):
        class FakePriceLabsClient:
            def __init__(self, credentials, *, base_url, timeout=30.0):
                self.credentials = credentials
                self.base_url = base_url
                self.timeout = timeout

            def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
                return {
                    "schema_version": "ratelette.pricelabs.snapshot/v1",
                    "listing": {"pms": pms, "id": listing_id},
                    "listing_prices": {
                        "prices": [
                            {"date": "2026-12-01", "price": 180, "currency": "EUR"},
                        ]
                    },
                    "include_neighborhood": include_neighborhood,
                    "reason": reason,
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            current_prices_path = root / "current-prices.csv"
            state_path = root / "pricelabs-state.json"
            with patch.dict(os.environ, {"RATELETTE_TEST_PRICELABS_KEY": "super-secret"}), patch(
                "ratelette.cli.PriceLabsClient",
                FakePriceLabsClient,
            ):
                code, output = self.run_cli(
                    "snapshot",
                    "--listing",
                    "demo-listing",
                    "--property-id",
                    "demo-property",
                    "--pricelabs-live",
                    "--pms",
                    "channex",
                    "--observed-at",
                    "2026-06-22T10:00:00Z",
                    "--pricelabs-api-key-env",
                    "RATELETTE_TEST_PRICELABS_KEY",
                    "--output-current-prices",
                    str(current_prices_path),
                    "--output-state",
                    str(state_path),
                    "--format",
                    "json",
                )

            self.assertEqual(code, 0)
            self.assertNotIn("super-secret", output)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.pricelabs.current_state/v1")
            self.assertFalse(payload["writes_enabled"])
            self.assertFalse(payload["provider_writes_enabled"])
            self.assertEqual(payload["summary"]["current_prices"], 1)
            self.assertNotIn("snapshot", payload)
            self.assertIn("demo-listing,2026-12-01,EUR,180", current_prices_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["summary"]["items"], 1)
            self.assertFalse(state["provider_writes_enabled"])
            self.assertIn("snapshot", state)
            self.assertNotIn("super-secret", state_path.read_text(encoding="utf-8"))
            preflight = check_provider_preflight(
                nowistay_state={
                    "schema_version": "ratelette.nowistay.current_state/v1",
                    "listing_id": "demo-listing",
                    "source": "nowistay-public-rest",
                    "errors": [],
                    "mode": "read-only",
                    "writes_enabled": False,
                    "provider_writes_enabled": False,
                    "provider_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(),
                    "observed_at": "2026-06-22T10:00:00+00:00",
                    "items": [{
                        "listing_id": "demo-listing",
                        "stay_date": "2026-12-01",
                        "currency": "EUR",
                        "price": "180",
                        "available": True,
                        "source": "nowistay-public-rest",
                        "observed_at": "2026-06-22T10:00:00+00:00",
                    }],
                },
                pricelabs_state=state,
                listing_id="demo-listing",
                pms="channex",
                exact_dates=["2026-12-01"],
                plan_currencies={"2026-12-01": "EUR"},
                reference_date="2026-06-22",
                max_evidence_age_days=0,
            )
            self.assertTrue(preflight["ready"], preflight["blocking_codes"])

    def test_recurring_daily_provider_steps_execute_twice_and_preserve_first_run(self):
        class FakePriceLabsClient:
            def __init__(self, credentials, *, base_url, timeout=30.0):
                pass

            def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
                return {
                    "schema_version": "ratelette.pricelabs.snapshot/v1",
                    "listing": {"pms": pms, "id": listing_id},
                    "listing_prices": {
                        "prices": [{"date": "2026-12-01", "price": 180, "currency": "EUR"}]
                    },
                }

        class FakeNowistayClient:
            def __init__(self, credentials, *, allowed_property_ids):
                self.receipts = []

            def calendar(self, *, property_id, window):
                self.receipts.append({
                    "method": "GET",
                    "route": "/public/v1/properties/987654/calendar",
                    "query": {"from": window.start, "to": window.end},
                    "status": 200,
                    "started_at": "2026-06-22T10:00:00+00:00",
                    "completed_at": "2026-06-22T10:00:01+00:00",
                    "response_sha256": "a" * 64,
                })
                return {
                    "propertyId": int(property_id),
                    "from": window.start,
                    "to": window.end,
                    "currency": "EUR",
                    "days": [{
                        "date": window.start,
                        "availability": 1,
                        "rate": 180,
                        "minStay": 2,
                        "maxStay": 30,
                        "stopSell": False,
                        "closedToArrival": False,
                        "closedToDeparture": False,
                        "restricted": False,
                        "restrictionReasons": [],
                    }],
                }

            def calendar_receipts(self):
                return list(self.receipts)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_root = root / "daily-sync-monitor"
            archive_root = root / "daily-sync-monitor-history"
            current_prices = run_root / "current-prices-pricelabs.csv"
            pricelabs_state = run_root / "pricelabs-state.json"
            pricelabs_command = (
                "snapshot",
                "--listing", "demo-listing",
                "--pricelabs-live",
                "--pms", "channex",
                "--observed-at", "2026-06-22T10:00:00Z",
                "--pricelabs-api-key-env", "RATELETTE_TEST_PRICELABS_KEY",
                "--output-current-prices", str(current_prices),
                "--output-state", str(pricelabs_state),
                "--recurring-run-root", str(run_root),
                "--recurring-run-archive-root", str(archive_root),
                "--format", "json",
            )
            nowistay_command = (
                "snapshot",
                "--nowistay-live",
                "--listing", "demo-listing",
                "--property-id", "987654",
                "--start-date", "2026-12-01",
                "--end-date", "2026-12-01",
                "--nowistay-client-id-env", "RATELETTE_TEST_NOWISTAY_ID",
                "--nowistay-client-secret-env", "RATELETTE_TEST_NOWISTAY_SECRET",
                "--output-state", str(run_root / "nowistay-state.json"),
                "--format", "json",
            )
            with patch.dict(os.environ, {
                "RATELETTE_TEST_PRICELABS_KEY": "super-secret",
                "RATELETTE_TEST_NOWISTAY_ID": "client-id",
                "RATELETTE_TEST_NOWISTAY_SECRET": "client-secret",
            }), patch(
                "ratelette.cli.PriceLabsClient",
                FakePriceLabsClient,
            ), patch(
                "ratelette.cli.NowistayClient",
                FakeNowistayClient,
            ):
                first_code, _first_output = self.run_cli(*pricelabs_command)
                self.assertEqual(first_code, 0)
                first_nowistay_code, _first_nowistay_output = self.run_cli(*nowistay_command)
                self.assertEqual(first_nowistay_code, 0)
                check_sync = run_root / "check-sync"
                check_sync.mkdir()
                (check_sync / "sync-check-summary.json").write_text("first-check", encoding="utf-8")

                second_code, _second_output = self.run_cli(*pricelabs_command)
                second_nowistay_code, _second_nowistay_output = self.run_cli(*nowistay_command)

            self.assertEqual(second_code, 0)
            self.assertEqual(second_nowistay_code, 0)
            archived_runs = list(archive_root.iterdir())
            self.assertEqual(len(archived_runs), 1)
            self.assertTrue((archived_runs[0] / "nowistay-state.json").is_file())
            self.assertEqual(
                (archived_runs[0] / "check-sync" / "sync-check-summary.json").read_text(
                    encoding="utf-8"
                ),
                "first-check",
            )
            self.assertTrue(pricelabs_state.is_file())
            self.assertTrue((run_root / "nowistay-state.json").is_file())

    def test_operator_scheduler_request_uses_whole_workflow_executor(self):
        completed = {
            "schema_version": "ratelette.scheduler.execution/v1",
            "request_id": "daily-monitor",
            "status": "completed",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "steps": [],
            "expected_outputs": {},
        }
        with patch(
            "ratelette.cli.execute_scheduler_request_artifact",
            return_value=completed,
        ) as execute:
            code, output = self.run_cli(
                "operator",
                "--run-scheduler-request",
                "--scheduler-request",
                "/private/daily-monitor.json",
                "--scheduler-request-sha256",
                "a" * 64,
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output), completed)
        execute.assert_called_once_with(
            "/private/daily-monitor.json",
            expected_execution_sha256="a" * 64,
        )

    def test_operator_scheduler_request_requires_artifact_path(self):
        code, _output, stderr = self.run_cli_with_stderr(
            "operator",
            "--run-scheduler-request",
        )

        self.assertEqual(code, 2)
        self.assertIn("--scheduler-request required", stderr)
        self.assertIn("--scheduler-request-sha256 required", stderr)

    def test_operator_six_month_review_writes_approval_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pricelabs_state = root / "pricelabs-state.json"
            nowistay_state = root / "nowistay-state.json"
            ranges = root / "ranges.csv"
            tips = root / "tips.csv"
            output_dir = root / "review"

            pricelabs_state.write_text(
                json.dumps(
                    {
                        "listing_id": "demo-listing",
                        "property_id": "demo-property",
                        "pms": "channex",
                        "items": [
                            {"stay_date": "2026-07-11", "currency": "EUR", "price": "100"},
                            {"stay_date": "2026-07-12", "currency": "EUR", "price": "95"},
                        ],
                        "snapshot": {
                            "overrides": {
                                "overrides": [
                                    {"date": "2026-07-11", "currency": "EUR", "min_price": "80", "max_price": "120"},
                                    {"date": "2026-07-12", "currency": "EUR", "min_price": "90", "max_price": "130"},
                                ]
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            nowistay_state.write_text(
                json.dumps(
                    {
                        "listing_id": "demo-listing",
                        "property_id": "demo-property",
                        "items": [
                            {"stay_date": "2026-07-11", "available": True},
                            {"stay_date": "2026-07-12", "available": True},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            ranges.write_text(
                "date,proposed_local_min_eur,proposed_target_eur,proposed_high_eur\n"
                "2026-07-11,90,120,140\n"
                "2026-07-12,90,120,130\n",
                encoding="utf-8",
            )
            tips.write_text(
                "date,price_tip,currency,captured_at,screenshot_ref,note\n"
                "2026-07-12,91,EUR,2026-07-10T12:00:00Z,shot#1,new tip\n",
                encoding="utf-8",
            )

            code, output = self.run_cli(
                "operator",
                "--six-month-review",
                "--listing",
                "demo-listing",
                "--pms",
                "channex",
                "--property-id",
                "demo-property",
                "--pricelabs-state",
                str(pricelabs_state),
                "--nowistay-state",
                str(nowistay_state),
                "--ranges",
                str(ranges),
                "--airbnb-tips",
                str(tips),
                "--start-date",
                "2026-07-11",
                "--end-date",
                "2026-07-12",
                "--output-dir",
                str(output_dir),
                "--generated-at",
                "2026-07-11T10:00:00Z",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertFalse(payload["provider_writes_enabled"])
            self.assertEqual(payload["summary"]["approval_candidate_dates"], 2)
            approval = json.loads((output_dir / "approval-package.json").read_text(encoding="utf-8"))
            self.assertFalse(approval["writes_enabled"])
            self.assertEqual(approval["summary"]["fixed_tip_candidates"], 1)
            self.assertEqual(approval["summary"]["minmax_only_candidates"], 1)
            self.assertEqual(approval["pms"], "channex")
            review = json.loads((output_dir / "six-month-review.json").read_text(encoding="utf-8"))
            self.assertEqual(review["pms"], "channex")

    def test_six_month_review_rejects_foreign_or_missing_snapshot_scope_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            day = "2030-04-10"
            scope = {"listing_id": "example-lodge", "property_id": "987654"}
            prices = {**scope, "pms": "demo-pms",
                      "items": [{"stay_date": day, "currency": "EUR", "price": "100"}],
                      "snapshot": {"listing": {"id": "example-lodge", "pms": "demo-pms"},
                                   "overrides": {"overrides": [{"date": day, "min_price": "90"}]}}}
            calendar = {**scope, "items": [{"stay_date": day, "available": True}]}
            (root / "ranges.csv").write_text(
                f"date,proposed_local_min_eur,proposed_target_eur,proposed_high_eur\n{day},90,120,140\n"
            )
            args = (
                "operator", "--six-month-review", "--listing", scope["listing_id"],
                "--pricelabs-state", str(root / "prices.json"), "--nowistay-state", str(root / "calendar.json"),
                "--ranges", str(root / "ranges.csv"), "--start-date", day, "--end-date", day,
                "--output-dir", str(root / "review"), "--format", "json",
            )

            def run(*options):
                (root / "prices.json").write_text(json.dumps(prices))
                (root / "calendar.json").write_text(json.dumps(calendar))
                return self.run_cli_with_stderr(*args, *options)

            def assert_blocked(*options):
                code, output, error = run(*options)
                self.assertEqual(code, 2)
                self.assertEqual(output, "")
                self.assertIn("snapshot scope", error)
                self.assertNotIn("foreign", error)
                self.assertFalse((root / "review").exists())

            requested = ("--property-id", scope["property_id"], "--pms", "demo-pms")
            for provider, state in (("prices", prices), ("calendar", calendar)):
                for field in ("listing_id", "property_id", "pms"):
                    with self.subTest(provider=provider, field=field), patch.dict(state):
                        state[field] = "foreign"
                        assert_blocked(*requested)
                        state.pop(field)
                        if field != "pms" or state is prices:
                            assert_blocked(*requested)
            for row, field, value in (
                (prices, "property_id", 987654),
                (calendar, "listing_id", None),
                (prices["items"][0], "pms", "foreign"),
                (calendar["items"][0], "listing_id", "foreign"),
                (prices["snapshot"]["listing"], "id", "foreign"),
                (prices["snapshot"]["overrides"]["overrides"][0], "propertyId", "foreign"),
            ):
                with self.subTest(field=field, value=value), patch.dict(row, {field: value}):
                    assert_blocked(*requested)
            with patch.dict(calendar, property_id="foreign"):
                assert_blocked()
            code, output, error = run()
            self.assertEqual(code, 0, error)
            self.assertFalse(json.loads(output)["provider_writes_enabled"])
            self.assertTrue((root / "review" / "approval-package.json").is_file())

    def test_snapshot_pricelabs_live_resolves_openclaw_auth_profile_when_env_is_absent(self):
        captured = {}

        class FakePriceLabsClient:
            def __init__(self, credentials, *, base_url, timeout=30.0):
                captured["credential"] = credentials.credential
                self.base_url = base_url
                self.timeout = timeout

            def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
                return {
                    "schema_version": "ratelette.pricelabs.snapshot/v1",
                    "listing": {"pms": pms, "id": listing_id},
                    "listing_prices": {
                        "prices": [
                            {"date": "2026-12-01", "price": 180, "currency": "EUR"},
                        ]
                    },
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secrets_path = root / "openclaw-secrets.json"
            config_path = root / "openclaw.json"
            profiles_path = root / "auth-profiles.json"
            state_path = root / "pricelabs-state.json"
            secrets_path.write_text(
                json.dumps(
                    {
                        "auth": {
                            "profiles": {
                                "pricelabs": {
                                    "example-lodge": {
                                        "api_key": "super-secret",
                                    }
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            config_path.write_text(
                json.dumps(
                    {
                        "secrets": {
                            "providers": {
                                "local_file": {
                                    "source": "file",
                                    "mode": "json",
                                    "path": str(secrets_path),
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            profiles_path.write_text(
                json.dumps(
                    {
                        "profiles": {
                            "pricelabs:example-lodge": {
                                "provider": "pricelabs",
                                "keyRef": {
                                    "id": "/auth/profiles/pricelabs/example-lodge/api_key",
                                    "provider": "local_file",
                                    "source": "file",
                                },
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True), patch(
                "ratelette.cli.PriceLabsClient",
                FakePriceLabsClient,
            ):
                code, output = self.run_cli(
                    "snapshot",
                    "--listing",
                    "demo-listing",
                    "--pricelabs-live",
                    "--pms",
                    "channex",
                    "--observed-at",
                    "2026-06-22T10:00:00Z",
                    "--pricelabs-api-key-env",
                    "RATELETTE_TEST_PRICELABS_KEY",
                    "--pricelabs-auth-profile",
                    "pricelabs:example-lodge",
                    "--pricelabs-auth-profiles-path",
                    str(profiles_path),
                    "--openclaw-config-path",
                    str(config_path),
                    "--output-state",
                    str(state_path),
                    "--format",
                    "json",
                )

            state = state_path.read_text(encoding="utf-8")

        self.assertEqual(code, 0)
        self.assertEqual(captured["credential"], "super-secret")
        self.assertNotIn("super-secret", output)
        self.assertNotIn("super-secret", state)

    def test_snapshot_pricelabs_live_reads_private_key_file_when_env_is_absent(self):
        captured = {}

        class FakePriceLabsClient:
            def __init__(self, credentials, *, base_url, timeout=30.0):
                captured["credential"] = credentials.credential

            def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
                return {
                    "schema_version": "ratelette.pricelabs.snapshot/v1",
                    "listing": {"pms": pms, "id": listing_id},
                    "listing_prices": {
                        "prices": [
                            {"date": "2026-12-01", "price": 180, "currency": "EUR"},
                        ]
                    },
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key_path = root / "pricelabs-api-key"
            state_path = root / "pricelabs-state.json"
            key_path.write_text("file-backed-secret\n", encoding="utf-8")
            key_path.chmod(0o400)
            with patch.dict(os.environ, {}, clear=True), patch(
                "ratelette.cli.PriceLabsClient",
                FakePriceLabsClient,
            ):
                code, output = self.run_cli(
                    "snapshot",
                    "--listing",
                    "demo-listing",
                    "--pricelabs-live",
                    "--pms",
                    "channex",
                    "--observed-at",
                    "2026-06-22T10:00:00Z",
                    "--pricelabs-api-key-env",
                    "RATELETTE_TEST_PRICELABS_KEY",
                    "--pricelabs-api-key-file",
                    str(key_path),
                    "--output-state",
                    str(state_path),
                    "--format",
                    "json",
                )

            state = state_path.read_text(encoding="utf-8")

        self.assertEqual(code, 0)
        self.assertEqual(captured["credential"], "file-backed-secret")
        self.assertNotIn("file-backed-secret", output)
        self.assertNotIn("file-backed-secret", state)

    def test_snapshot_pricelabs_live_requires_metadata_and_key(self):
        code, _output, stderr = self.run_cli_with_stderr(
            "snapshot",
            "--pricelabs-live",
        )

        self.assertEqual(code, 2)
        self.assertIn("--listing", stderr)
        self.assertIn("--pms", stderr)
        self.assertNotIn("--observed-at", stderr)

        with patch.dict(os.environ, {}, clear=True):
            code, _output, stderr = self.run_cli_with_stderr(
                "snapshot",
                "--pricelabs-live",
                "--listing",
                "demo-listing",
                "--pms",
                "channex",
                "--observed-at",
                "2026-06-22T10:00:00Z",
                "--pricelabs-api-key-env",
                "RATELETTE_TEST_PRICELABS_KEY",
            )

        self.assertEqual(code, 2)
        self.assertIn("missing PriceLabs API key env var: RATELETTE_TEST_PRICELABS_KEY", stderr)

    def test_approval_record_and_list_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = root / "plan.json"
            ledger_path = root / "approvals.jsonl"
            plan_path.write_text(
                json.dumps(
                    {
                        "schema_version": "ratelette.plan_envelope/v1",
                        "id": "plan-1",
                        "mode": "review-only",
                        "writes_enabled": False,
                        "changes": [],
                    }
                ),
                encoding="utf-8",
            )

            code, output = self.run_cli(
                "approval",
                "--ledger",
                str(ledger_path),
                "--record",
                "--plan",
                str(plan_path),
                "--approver",
                "demo-approver",
                "--decision",
                "approved",
                "--decided-at",
                "2026-06-22T10:00:00Z",
                "--evidence-ref",
                "review:1",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["summary"]["records"], 1)
            self.assertFalse(payload["writes_enabled"])
            self.assertEqual(payload["records"][0]["plan_id"], "plan-1")

            code, output = self.run_cli(
                "approval",
                "--ledger",
                str(ledger_path),
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["summary"]["counts"]["approved"], 1)

    def test_approval_record_requires_local_metadata(self):
        code, _output, stderr = self.run_cli_with_stderr(
            "approval",
            "--ledger",
            "approvals.jsonl",
            "--record",
        )

        self.assertEqual(code, 2)
        self.assertIn("--plan", stderr)
        self.assertIn("--approver", stderr)
        self.assertIn("--decision", stderr)

    def test_all_planned_commands_are_available(self):
        for command in ("snapshot", "analyze", "plan", "diff", "pack", "export-approval"):
            with self.subTest(command=command):
                code, output = self.run_cli(command)

                self.assertEqual(code, 0)
                self.assertIn(f"Ratelette {command}", output)
                self.assertIn("Writes enabled: no", output)

    def test_apply_without_dry_run_is_disabled(self):
        code, _output, stderr = self.run_cli_with_stderr("apply")

        self.assertEqual(code, 2)
        self.assertIn("write-capable apply is not approved", stderr)

    def test_apply_dry_run_requires_local_inputs(self):
        code, _output, stderr = self.run_cli_with_stderr("apply", "--dry-run")

        self.assertEqual(code, 2)
        self.assertIn("--plan", stderr)
        self.assertIn("--output-dir", stderr)

    def test_apply_dry_run_writes_local_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = root / "plan.json"
            output_dir = root / "reports-private" / "apply-dry-run"
            plan_path.write_text(
                json.dumps(
                    {
                        "schema_version": "ratelette.plan_envelope/v1",
                        "id": "plan-1",
                        "created_at": "2026-06-22T10:00:00Z",
                        "mode": "review-only",
                        "writes_enabled": False,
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
                ),
                encoding="utf-8",
            )

            code, output = self.run_cli(
                "apply",
                "--dry-run",
                "--plan",
                str(plan_path),
                "--output-dir",
                str(output_dir),
                "--provider",
                "pricelabs",
                "--generated-at",
                "2026-06-22T10:15:00Z",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.apply_dry_run/v1")
            self.assertEqual(payload["mode"], "dry-run")
            self.assertFalse(payload["writes_enabled"])
            self.assertFalse(payload["provider_writes_enabled"])
            self.assertFalse(payload["live_apply_approved"])
            self.assertEqual(payload["provider"], "pricelabs")
            self.assertEqual(payload["summary"]["changes"], 1)
            self.assertEqual(payload["provider_payloads"][0]["write_endpoint"], None)
            self.assertFalse(payload["provider_payloads"][0]["credential_required"])
            self.assertTrue((output_dir / "execution-envelope.json").is_file())
            self.assertTrue((output_dir / "checklist.md").is_file())
            checklist = (output_dir / "checklist.md").read_text(encoding="utf-8")
            self.assertIn("Provider writes enabled: no", checklist)
            self.assertIn("write-capable provider adapter requires a separate explicit approval", checklist)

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
        self.assertEqual(payload["counts"]["booking_history"], 2)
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

    def test_analyze_evidence_manifest_booking_history_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "booking-history",
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.booking_history/v1")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["summary"]["booked_nights"], 1)
        self.assertEqual(payload["summary"]["available_nights"], 1)

    def test_analyze_evidence_manifest_generated_ranges_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "generated-ranges",
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.generated_ranges/v1")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["summary"]["ranges"], 1)

    def test_analyze_generated_ranges_rejects_bad_ratio(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, _output, stderr = self.run_cli_with_stderr(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "generated-ranges",
                "--range-floor-ratio",
                "1.50",
            )

        self.assertEqual(code, 2)
        self.assertIn("floor_ratio", stderr)

    def test_analyze_evidence_manifest_strategy_ranges_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = self.write_evidence_bundle(root)
            strategy_path = root / "strategy.json"
            strategy_path.write_text(
                json.dumps(
                    {
                        "schema_version": "ratelette.strategy/v1",
                        "event_windows": [
                            {
                                "name": "christmas-market",
                                "start_date": "2026-12-01",
                                "end_date": "2026-12-31",
                                "target_multiplier": "1.20",
                            }
                        ],
                        "cost_constraints": {
                            "minimum_price_by_currency": {"EUR": "200"},
                        },
                    }
                ),
                encoding="utf-8",
            )

            code, output = self.run_cli(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "strategy-ranges",
                "--strategy-config",
                str(strategy_path),
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.strategy_ranges/v1")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["summary"]["ranges"], 1)

    def test_analyze_strategy_ranges_requires_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_evidence_bundle(Path(tmp))

            code, _output, stderr = self.run_cli_with_stderr(
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "strategy-ranges",
            )

        self.assertEqual(code, 2)
        self.assertIn("--strategy-config", stderr)

    def test_workflow_daily_snapshot_writes_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output_path = root / "daily-workflow.json"

            code, output = self.run_cli(
                "workflow",
                "--daily-snapshot",
                "--listing",
                "demo-listing",
                "--property-id",
                "demo-property",
                "--work-dir",
                str(root),
                "--run-date",
                "2026-06-22",
                "--observed-at",
                "2026-06-22T10:00:00Z",
                "--evidence-manifest",
                str(root / "manifest.json"),
                "--strategy-config",
                str(root / "strategy.json"),
                "--pricelabs-api-key-env",
                "RATELETTE_TEST_PRICELABS_KEY",
                "--output-workflow",
                str(output_path),
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            written = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(payload["schema_version"], "ratelette.daily_workflow/v1")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["steps"][0]["provider_writes_enabled"], False)
        self.assertEqual(written["outputs"]["workflow_manifest"], payload["outputs"]["workflow_manifest"])
        self.assertNotIn("super-secret", output)

    def test_workflow_daily_snapshot_requires_listing_and_work_dir(self):
        code, _output, stderr = self.run_cli_with_stderr("workflow", "--daily-snapshot")

        self.assertEqual(code, 2)
        self.assertIn("--listing", stderr)
        self.assertIn("--work-dir", stderr)

    def test_workflow_operator_scheduler_requests_writes_draft_cron_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = root / "plan.json"
            output_dir = root / "scheduler"
            plan_path.write_text(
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
                                "listing_id": "demo-listing",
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

            code, output = self.run_cli(
                "workflow",
                "--operator-scheduler-requests",
                "--listing",
                "demo-listing",
                "--property-id",
                "987654",
                "--work-dir",
                str(root / "runs"),
                "--plan",
                str(plan_path),
                "--run-date",
                "2026-06-22",
                "--observed-at",
                "2026-06-22T10:00:00+09:00",
                "--post-write-at",
                "2026-06-22T10:00:00+09:00",
                "--pricelabs-api-key-env",
                "RATELETTE_TEST_PRICELABS_KEY",
                "--output-scheduler-requests",
                str(output_dir),
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.operator.scheduler_requests/v1")
            self.assertFalse(payload["cron_install_enabled"])
            self.assertTrue(payload["installable"])
            self.assertEqual(payload["summary"]["draft_requests"], 4)
            self.assertTrue((output_dir / "scheduler-request-package.json").is_file())
            self.assertTrue((output_dir / "daily-monitor-cron-request.json").is_file())
            self.assertTrue((output_dir / "delayed-sync-check-next-morning-cron-request.json").is_file())
            self.assertNotIn("super-secret", output)

    def test_workflow_operator_scheduler_requests_requires_plan_and_output_dir(self):
        code, _output, stderr = self.run_cli_with_stderr(
            "workflow",
            "--operator-scheduler-requests",
            "--listing",
            "demo-listing",
            "--work-dir",
            "runs",
        )

        self.assertEqual(code, 2)
        self.assertIn("--property-id", stderr)
        self.assertIn("--plan", stderr)
        self.assertIn("--output-scheduler-requests", stderr)

    def test_operator_prepare_writes_local_approval_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = self.write_evidence_bundle(root)
            (root / "booking-history.csv").write_text(
                "listing_id,stay_date,occupancy_status,currency,adr,revenue,nights,source,evidence_ref,observed_at,channel,booking_ref,note\n"
                "demo-listing,2026-12-24,available,EUR,,,1,fixture,history:1,2026-06-20T12:00:00Z,,,\n",
                encoding="utf-8",
            )
            output_dir = root / "operator"

            code, output = self.run_cli(
                "operator",
                "--prepare",
                "--evidence-manifest",
                str(manifest_path),
                "--output-dir",
                str(output_dir),
                "--reference-date",
                "2026-06-22",
                "--max-evidence-age-days",
                "7",
                "--generated-at",
                "2026-06-22T12:00:00Z",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.operator.prepare/v1")
            self.assertFalse(payload["writes_enabled"])
            self.assertFalse(payload["provider_writes_enabled"])
            self.assertEqual(payload["summary"]["plan_changes"], 1)
            self.assertTrue((output_dir / "normalized-tip-rows.json").is_file())
            self.assertTrue((output_dir / "warning-blocker-report.json").is_file())
            self.assertTrue((output_dir / "plan.json").is_file())
            self.assertTrue((output_dir / "plan.sha256").is_file())
            self.assertTrue((output_dir / "approval-request.md").is_file())

    def test_operator_apply_approved_fake_transport_writes_local_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = {
                "schema_version": "ratelette.plan_envelope/v1",
                "id": "plan-cli-apply",
                "created_at": "2026-06-22T12:00:00Z",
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
                        "before_price": "240",
                        "after_price": "255",
                        "delta": "15",
                        "delta_percent": "0.0625",
                        "reason": "airbnb-tip-objective",
                        "evidence_ref": "screenshots/dec24.png",
                        "risk_flags": [],
                    }
                ],
                "approvals": [],
            }
            plan_path = root / "plan.json"
            ledger_path = root / "approval-ledger.jsonl"
            output_dir = root / "operator-apply"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            approval = approval_entry_from_plan(
                plan,
                approver="Example Owner",
                decision="approved",
                decided_at="2026-06-22T12:05:00Z",
            )
            ledger_path.write_text(json.dumps(approval.as_dict(), sort_keys=True) + "\n", encoding="utf-8")

            code, output = self.run_cli(
                "operator",
                "--apply-approved",
                "--fake-transport",
                "--plan",
                str(plan_path),
                "--approval-ledger",
                str(ledger_path),
                "--output-dir",
                str(output_dir),
                "--pms",
                "channex",
                "--exact-listing",
                "demo-listing",
                "--exact-date",
                "2026-12-24",
                "--execution-id",
                "exec-cli",
                "--after-snapshot-path",
                "reports-private/after.json",
                "--generated-at",
                "2026-06-22T12:10:00Z",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.operator.apply_approved/v1")
            self.assertEqual(payload["transport"], "local-fake")
            self.assertFalse(payload["provider_writes_enabled"])
            self.assertEqual(payload["summary"]["verified"], 1)
            self.assertTrue((output_dir / "execution-summary.json").is_file())
            self.assertTrue((output_dir / "chunk-01-readback-verification.json").is_file())

    def test_operator_apply_approved_requires_fake_transport_in_slice_b(self):
        code, _output, stderr = self.run_cli_with_stderr("operator", "--apply-approved")

        self.assertEqual(code, 2)
        self.assertIn("--fake-transport", stderr)

    def test_operator_check_sync_writes_local_read_only_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = {
                "schema_version": "ratelette.plan_envelope/v1",
                "id": "plan-cli-sync",
                "created_at": "2026-06-22T12:00:00Z",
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
                        "before_price": "240",
                        "after_price": "255",
                        "delta": "15",
                        "delta_percent": "0.0625",
                        "reason": "airbnb-tip-objective",
                        "evidence_ref": "screenshots/dec24.png",
                        "risk_flags": [],
                    }
                ],
                "approvals": [],
            }
            pricelabs_state = {
                "schema_version": "ratelette.pricelabs.current_state/v1",
                "listing_id": "demo-listing",
                "pms": "channex",
                "observed_at": "2026-06-22T13:00:00Z",
                "source": "fixture",
                "items": [
                    {"listing_id": "demo-listing", "stay_date": "2026-12-24", "currency": "EUR", "price": "255"}
                ],
                "snapshot": {
                    "overrides": {
                        "overrides": [
                            {"date": "2026-12-24", "currency": "EUR", "price": "255", "price_type": "fixed"}
                        ]
                    }
                },
            }
            nowistay_state = {
                "schema_version": "ratelette.nowistay.current_state/v1",
                "listing_id": "demo-listing",
                "property_id": "demo-property",
                "observed_at": "2026-06-22T13:05:00Z",
                "source": "fixture",
                "items": [
                    {
                        "listing_id": "demo-listing",
                        "stay_date": "2026-12-24",
                        "currency": "EUR",
                        "price": "255",
                        "available": True,
                        "min_stay": 1,
                    }
                ],
            }
            plan_path = root / "plan.json"
            pricelabs_state_path = root / "pricelabs-state.json"
            nowistay_state_path = root / "nowistay-state.json"
            output_dir = root / "operator-sync"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            pricelabs_state_path.write_text(json.dumps(pricelabs_state), encoding="utf-8")
            nowistay_state_path.write_text(json.dumps(nowistay_state), encoding="utf-8")

            code, output = self.run_cli(
                "operator",
                "--check-sync",
                "--plan",
                str(plan_path),
                "--pricelabs-state",
                str(pricelabs_state_path),
                "--nowistay-state",
                str(nowistay_state_path),
                "--output-dir",
                str(output_dir),
                "--generated-at",
                "2026-06-22T13:10:00Z",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.operator.check_sync/v1")
            self.assertFalse(payload["provider_writes_enabled"])
            self.assertFalse(payload["live_provider_call"])
            self.assertEqual(payload["summary"]["synced"], 1)
            self.assertTrue((output_dir / "sync-check-summary.json").is_file())
            self.assertTrue((output_dir / "target-sync-check.csv").is_file())
            self.assertTrue((output_dir / "target-pricelabs-effective-check.json").is_file())
            self.assertTrue((output_dir / "target-pricelabs-overrides-check.json").is_file())
            self.assertTrue((output_dir / "target-nowistay-ari-check.json").is_file())

    def test_operator_check_sync_requires_local_state_files(self):
        code, _output, stderr = self.run_cli_with_stderr("operator", "--check-sync")

        self.assertEqual(code, 2)
        self.assertIn("--pricelabs-state", stderr)
        self.assertIn("--nowistay-state", stderr)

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
                "--bucket-limit",
                "2",
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], "ratelette.plan_review_report/v1")
        self.assertIn("urgency", payload["summary"]["counts"])
        self.assertIn("action_buckets", payload["summary"])

    def test_pack_writes_current_state_report_pack_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = self.write_evidence_bundle(root)
            output_dir = root / "reports-private" / "pack"

            code, output = self.run_cli(
                "pack",
                "--evidence-manifest",
                str(manifest_path),
                "--output-dir",
                str(output_dir),
                "--reference-date",
                "2026-06-22",
                "--max-evidence-age-days",
                "7",
                "--bucket-limit",
                "2",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.current_state_report_pack/v1")
            self.assertEqual(payload["status"], "complete")
            self.assertFalse(payload["writes_enabled"])
            output_names = {item["name"] for item in payload["outputs"]}
            self.assertIn("trust-json", output_names)
            self.assertIn("price-comparison-json", output_names)
            self.assertIn("plan-json", output_names)
            self.assertIn("review-json", output_names)
            self.assertIn("manifest-json", output_names)
            for item in payload["outputs"]:
                self.assertTrue(Path(item["path"]).is_file(), item["path"])
            manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "complete")

    def test_pack_refuses_stale_evidence_but_writes_partial_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = self.write_evidence_bundle(root)
            (root / "current-prices.csv").write_text(
                "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
                "demo-listing,2026-12-24,EUR,250,fixture,fixture:1,2026-05-01T10:00:00Z\n",
                encoding="utf-8",
            )
            output_dir = root / "reports-private" / "pack"

            code, output = self.run_cli(
                "pack",
                "--evidence-manifest",
                str(manifest_path),
                "--output-dir",
                str(output_dir),
                "--reference-date",
                "2026-06-22",
                "--max-evidence-age-days",
                "7",
                "--format",
                "json",
            )

            self.assertEqual(code, 2)
            payload = json.loads(output)
            self.assertEqual(payload["status"], "not-reviewable")
            self.assertIn("stale-current-prices", payload["issues"])
            output_names = {item["name"] for item in payload["outputs"]}
            self.assertIn("trust-json", output_names)
            self.assertIn("price-comparison-json", output_names)
            self.assertNotIn("plan-json", output_names)
            self.assertTrue((output_dir / "manifest.json").is_file())

    def test_pack_writes_failure_manifest_for_missing_evidence_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output_dir = root / "reports-private" / "pack"

            code, output = self.run_cli(
                "pack",
                "--evidence-manifest",
                str(root / "missing.json"),
                "--output-dir",
                str(output_dir),
                "--format",
                "json",
            )

            self.assertEqual(code, 2)
            payload = json.loads(output)
            self.assertEqual(payload["status"], "failed")
            self.assertTrue(payload["errors"])
            self.assertTrue((output_dir / "manifest.json").is_file())

    def test_export_approval_writes_review_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = self.write_evidence_bundle(root)
            code, plan_output = self.run_cli(
                "plan",
                "--evidence-manifest",
                str(manifest_path),
                "--format",
                "json",
            )
            self.assertEqual(code, 0)
            plan_path = root / "plan.json"
            plan_path.write_text(plan_output, encoding="utf-8")
            output_dir = root / "reports-private" / "approval"

            code, output = self.run_cli(
                "export-approval",
                "--plan",
                str(plan_path),
                "--output-dir",
                str(output_dir),
                "--evidence-link",
                "trust.json",
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["schema_version"], "ratelette.approval_ready_export/v1")
            self.assertEqual(payload["status"], "approval-ready")
            self.assertFalse(payload["writes_enabled"])
            self.assertIn("hash", payload["plan"])
            self.assertEqual(payload["evidence_links"], ["trust.json"])
            self.assertTrue((output_dir / "package.json").is_file())
            self.assertTrue((output_dir / "summary.md").is_file())
            self.assertTrue((output_dir / "approval-form.md").is_file())

    def test_export_approval_marks_safety_blockers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_path = root / "plan.json"
            plan_path.write_text(
                json.dumps(
                    {
                        "schema_version": "ratelette.plan_envelope/v1",
                        "id": "plan-1",
                        "created_at": "2026-06-22T10:00:00Z",
                        "mode": "review-only",
                        "writes_enabled": False,
                        "requires_human_approval": True,
                        "approval_status": "reviewable",
                        "approval_blockers": [],
                        "changes": [],
                        "approvals": [],
                    }
                ),
                encoding="utf-8",
            )
            safety_path = root / "safety.json"
            safety_path.write_text(
                json.dumps(
                    {
                        "schema_version": "ratelette.plan_safety_report/v1",
                        "status": "approval-blocked",
                        "approval_blocked": True,
                        "blocking_codes": ["missing-previous-state"],
                        "summary": {"issues": 1},
                    }
                ),
                encoding="utf-8",
            )
            output_dir = root / "reports-private" / "approval"

            code, output = self.run_cli(
                "export-approval",
                "--plan",
                str(plan_path),
                "--safety-report",
                str(safety_path),
                "--output-dir",
                str(output_dir),
                "--format",
                "json",
            )

            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["status"], "approval-blocked")
            self.assertTrue(payload["approval_blocked"])
            self.assertIn("missing-previous-state", payload["approval_form"]["approval_blockers"])
            form = (output_dir / "approval-form.md").read_text(encoding="utf-8")
            self.assertIn("Approval blocked: yes", form)


if __name__ == "__main__":
    unittest.main()

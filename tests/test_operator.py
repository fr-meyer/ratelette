import json
import tempfile
import unittest
from pathlib import Path

from ratelette.evidence.workspace import load_local_evidence_bundle
from ratelette.operator import (
    BLOCKER_BOOKED_OR_BLOCKED,
    LocalFakePriceLabsTransport,
    OPERATOR_APPLY_APPROVED_SCHEMA,
    OPERATOR_CHECK_SYNC_SCHEMA,
    OPERATOR_PREPARE_SCHEMA,
    WARNING_ABOVE_MAX,
    WARNING_BELOW_FLOOR,
    build_operator_apply_approved_package,
    build_operator_check_sync_package,
    build_operator_prepare_package,
    render_approval_request_markdown,
    render_operator_apply_approved_text,
    render_operator_check_sync_text,
    render_operator_prepare_text,
    write_operator_apply_approved_package,
    write_operator_check_sync_package,
    write_operator_prepare_package,
)
from ratelette.approval_ledger import approval_entry_from_plan
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pricelabs_writer import PriceLabsOverrideWriter


def write_operator_fixture(root: Path) -> Path:
    (root / "ranges.csv").write_text(
        "listing_id,stay_date,currency,local_min,target,local_max,source,evidence_ref,evidence_observed_at,valid_from,valid_to,note\n"
        "demo-listing,2026-12-24,EUR,180,240,320,manual,range:1,2026-06-22T09:00:00Z,,,below-floor warning\n"
        "demo-listing,2026-12-25,EUR,180,240,320,manual,range:2,2026-06-22T09:00:00Z,,,above-max warning\n"
        "demo-listing,2026-12-26,EUR,180,240,320,manual,range:3,2026-06-22T09:00:00Z,,,booked blocker\n",
        encoding="utf-8",
    )
    (root / "current-prices.csv").write_text(
        "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
        "demo-listing,2026-12-24,EUR,240,fixture,current:1,2026-06-22T10:00:00Z\n"
        "demo-listing,2026-12-25,EUR,240,fixture,current:2,2026-06-22T10:00:00Z\n"
        "demo-listing,2026-12-26,EUR,240,fixture,current:3,2026-06-22T10:00:00Z\n",
        encoding="utf-8",
    )
    (root / "airbnb-tips.csv").write_text(
        "date,price_tip,currency,captured_at,screenshot_ref,note\n"
        "2026-12-24,170,EUR,2026-06-22T11:00:00Z,screenshots/dec24.png,below floor but screenshot-backed\n"
        "2026-12-25,350,EUR,2026-06-22T11:00:00Z,screenshots/dec25.png,above max but screenshot-backed\n"
        "2026-12-26,260,EUR,2026-06-22T11:00:00Z,screenshots/dec26.png,booked target\n",
        encoding="utf-8",
    )
    (root / "booking-history.csv").write_text(
        "listing_id,stay_date,occupancy_status,currency,adr,revenue,nights,source,evidence_ref,observed_at,channel,booking_ref,note\n"
        "demo-listing,2026-12-24,available,EUR,,,1,fixture,booking:1,2026-06-22T10:30:00Z,,,\n"
        "demo-listing,2026-12-25,available,EUR,,,1,fixture,booking:2,2026-06-22T10:30:00Z,,,\n"
        "demo-listing,2026-12-26,booked,EUR,240,,1,fixture,booking:3,2026-06-22T10:30:00Z,airbnb,booking-3,held\n",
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


class OperatorPrepareTests(unittest.TestCase):
    def prepare_tips(self, rows, current="240"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = write_operator_fixture(root)
            (root / "current-prices.csv").write_text(
                "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
                f"demo-listing,2026-12-24,EUR,{current},fixture,current:1,2026-06-22T10:00:00Z\n",
                encoding="utf-8",
            )
            (root / "airbnb-tips.csv").write_text(
                "date,price_tip,currency,captured_at,screenshot_ref\n"
                + "".join(f"2026-12-24,{row}\n" for row in rows),
                encoding="utf-8",
            )
            return build_operator_prepare_package(
                load_local_evidence_bundle(manifest), reference_date="2026-06-22",
                max_evidence_age_days=7, generated_at="2026-06-22T12:00:00Z",
            )

    def test_foreign_tip_is_held_and_absent_from_approval_wording(self):
        result = self.prepare_tips(["350,USD,2026-06-22T11:00:00Z,foreign"])
        row, = result.package["normalized_tip_rows"]
        self.assertEqual(result.package["status"], "blocked")
        self.assertEqual(row["status"], "held")
        self.assertIn("currency-mismatch", row["blockers"])
        self.assertEqual((row["evidence"]["price_tip"], row["evidence"]["currency"]), ("350", "USD"))
        self.assertIsNone(row["target_price"])
        self.assertFalse(row["approvable"])
        self.assertEqual(row["warnings"], [])
        self.assertEqual(result.plan.changes, [])
        self.assertEqual(result.plan.approval_status, "approval-blocked")
        self.assertTrue(result.approval_package["approval_blocked"])
        self.assertEqual(result.approval_package["diff"], [])
        request = render_approval_request_markdown(result.package, result.plan.as_dict())
        self.assertNotIn("Approve Ratelette apply-approved", request)
        self.assertNotIn("350 EUR", request)

        result = self.prepare_tips(["350,EUR,2026-06-22T11:00:00Z,local"])
        row, = result.package["normalized_tip_rows"]
        self.assertEqual(row["status"], "ready")
        self.assertTrue(row["approvable"])
        self.assertIn(WARNING_ABOVE_MAX, row["warnings"])
        self.assertFalse(result.approval_package["approval_blocked"])
        change, = result.approval_package["diff"]
        self.assertEqual((change["after_price"], change["currency"]), ("350", "EUR"))
        request = render_approval_request_markdown(result.package, result.plan.as_dict())
        self.assertIn("2026-12-24=350 EUR", request)

    def test_operator_selects_latest_instant_even_when_new_tip_already_matches(self):
        old = "350,EUR,2026-06-22T13:00:00+03:00,old"
        new = "255,EUR,2026-06-22T11:00:00Z,new"
        for rows in ((old, new), (new, old)):
            with self.subTest(rows=rows):
                result = self.prepare_tips(rows)
                row, = result.package["normalized_tip_rows"]
                self.assertEqual(row["status"], "ready")
                self.assertEqual(row["warnings"], [])
                change, = result.approval_package["diff"]
                self.assertEqual((change["after_price"], change["evidence_ref"]), ("255", "new"))

                result = self.prepare_tips(rows, current="255")
                row, = result.package["normalized_tip_rows"]
                self.assertEqual(row["status"], "already-matching")
                self.assertEqual(row["evidence"]["screenshot_ref"], "new")
                self.assertFalse(row["approvable"])
                self.assertEqual(result.plan.changes, [])
                self.assertEqual(result.approval_package["diff"], [])

    def test_conflicting_prices_or_currencies_at_same_instant_are_held(self):
        first = "350,EUR,2026-06-22T10:00:00Z,first"
        for second in ("255,EUR,2026-06-22T12:00:00+02:00,second",
                       "350,USD,2026-06-22T12:00:00+02:00,second"):
            for rows in ((first, second), (second, first)):
                with self.subTest(rows=rows):
                    result = self.prepare_tips(rows)
                    row, = result.package["normalized_tip_rows"]
                    self.assertEqual(row["status"], "held")
                    self.assertIn("duplicate-date-ambiguous", row["blockers"])
                    self.assertFalse(row["approvable"])
                    self.assertEqual(result.approval_package["diff"], [])

    def test_prepare_includes_warning_dates_and_holds_booked_blockers(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = write_operator_fixture(Path(tmp))
            bundle = load_local_evidence_bundle(manifest_path)

            result = build_operator_prepare_package(
                bundle,
                reference_date="2026-06-22",
                max_evidence_age_days=7,
                generated_at="2026-06-22T12:00:00Z",
            )

        package = result.package
        self.assertEqual(package["schema_version"], OPERATOR_PREPARE_SCHEMA)
        self.assertFalse(package["writes_enabled"])
        self.assertFalse(package["provider_writes_enabled"])
        self.assertEqual(package["summary"]["ready"], 2)
        self.assertEqual(package["summary"]["held"], 1)
        self.assertEqual(package["summary"]["plan_changes"], 2)
        self.assertEqual(len(result.plan.changes), 2)

        rows = {row["stay_date"]: row for row in package["normalized_tip_rows"]}
        self.assertEqual(rows["2026-12-24"]["status"], "ready")
        self.assertIn(WARNING_BELOW_FLOOR, rows["2026-12-24"]["warnings"])
        self.assertEqual(rows["2026-12-25"]["status"], "ready")
        self.assertIn(WARNING_ABOVE_MAX, rows["2026-12-25"]["warnings"])
        self.assertEqual(rows["2026-12-26"]["status"], "held")
        self.assertIn(BLOCKER_BOOKED_OR_BLOCKED, rows["2026-12-26"]["blockers"])

    def test_prepare_contracts_define_future_shapes_without_provider_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = write_operator_fixture(Path(tmp))
            bundle = load_local_evidence_bundle(manifest_path)
            result = build_operator_prepare_package(
                bundle,
                reference_date="2026-06-22",
                max_evidence_age_days=7,
                generated_at="2026-06-22T12:00:00Z",
            )

        contracts = result.package["contracts"]
        self.assertEqual(contracts["prepare"]["schema_version"], OPERATOR_PREPARE_SCHEMA)
        self.assertEqual(contracts["apply-approved"]["schema_version"], OPERATOR_APPLY_APPROVED_SCHEMA)
        self.assertEqual(contracts["check-sync"]["schema_version"], OPERATOR_CHECK_SYNC_SCHEMA)
        self.assertFalse(contracts["prepare"]["provider_writes_enabled"])
        self.assertFalse(contracts["check-sync"]["provider_writes_enabled"])
        self.assertEqual(contracts["apply-approved"]["provider"], "pricelabs")
        self.assertTrue(contracts["apply-approved"]["requires_approval"])
        self.assertFalse(result.plan.writes_enabled)
        self.assertFalse(result.approval_package["writes_enabled"])

    def test_write_prepare_package_outputs_plan_hash_and_approval_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = write_operator_fixture(root)
            bundle = load_local_evidence_bundle(manifest_path)
            result = build_operator_prepare_package(
                bundle,
                reference_date="2026-06-22",
                max_evidence_age_days=7,
                generated_at="2026-06-22T12:00:00Z",
            )
            output_dir = root / "operator"

            package = write_operator_prepare_package(output_dir, result)

            self.assertTrue((output_dir / "plan.json").is_file())
            self.assertTrue((output_dir / "plan.sha256").is_file())
            self.assertTrue((output_dir / "approval-request.md").is_file())
            self.assertIn("Approve Ratelette apply-approved", (output_dir / "approval-request.md").read_text(encoding="utf-8"))
            self.assertEqual(package["outputs"]["plan_json"], str(output_dir.resolve() / "plan.json"))
            self.assertIn("Writes enabled: no", render_operator_prepare_text(package))


class OperatorApplyApprovedTests(unittest.TestCase):
    def make_plan(self, count=8):
        changes = []
        for day in range(1, count + 1):
            changes.append(
                {
                    "listing_id": "demo-listing",
                    "stay_date": f"2026-12-{day:02d}",
                    "currency": "EUR",
                    "before_price": "240",
                    "after_price": str(250 + day),
                    "delta": str(10 + day),
                    "delta_percent": "0.0500",
                    "reason": "airbnb-tip-objective",
                    "evidence_ref": f"screenshots/2026-12-{day:02d}.png",
                    "risk_flags": [],
                }
            )
        return {
            "schema_version": "ratelette.plan_envelope/v1",
            "id": "plan-apply",
            "created_at": "2026-06-22T12:00:00Z",
            "mode": "review-only",
            "writes_enabled": False,
            "trusted_current_state": True,
            "requires_human_approval": True,
            "approval_status": "reviewable",
            "approval_blockers": [],
            "changes": changes,
            "approvals": [],
        }

    def make_writer(self):
        transport = LocalFakePriceLabsTransport()
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-fake-key"),
            transport=transport,
            writes_enabled=True,
            local_fake_mode=True,
        )
        return writer, transport

    def test_apply_approved_attempts_full_set_across_internal_chunks(self):
        plan = self.make_plan(count=8)
        approval = approval_entry_from_plan(
            plan,
            approver="Example Owner",
            decision="approved",
            decided_at="2026-06-22T12:05:00Z",
        )
        writer, transport = self.make_writer()

        result = build_operator_apply_approved_package(
            plan_payload=plan,
            approval_entries=[approval],
            writer=writer,
            pms="channex",
            exact_listing="demo-listing",
            exact_dates=[change["stay_date"] for change in plan["changes"]],
            execution_id="exec-apply",
            after_snapshot_path="reports-private/after.json",
            generated_at="2026-06-22T12:10:00Z",
        )

        package = result.package
        self.assertEqual(package["schema_version"], OPERATOR_APPLY_APPROVED_SCHEMA)
        self.assertEqual(package["mode"], "apply-approved-local-fake")
        self.assertFalse(package["provider_writes_enabled"])
        self.assertEqual(package["summary"]["approved_dates"], 8)
        self.assertEqual(package["summary"]["attempted"], 8)
        self.assertEqual(package["summary"]["written"], 8)
        self.assertEqual(package["summary"]["verified"], 8)
        self.assertEqual(package["summary"]["chunks"], 2)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(len(transport.calls[0]["body"]["overrides"]), 7)
        self.assertEqual(len(transport.calls[1]["body"]["overrides"]), 1)
        self.assertEqual(package["chunks"][0]["dates"], [f"2026-12-{day:02d}" for day in range(1, 8)])
        self.assertEqual(package["chunks"][1]["dates"], ["2026-12-08"])
        self.assertEqual(
            package["chunks"][0]["readback_verification"]["rows"][0]["status"],
            "stored-override-verified",
        )

    def test_apply_approved_refuses_missing_exact_approval_before_transport(self):
        plan = self.make_plan(count=1)
        writer, transport = self.make_writer()

        with self.assertRaisesRegex(ValueError, "no approved ledger entry"):
            build_operator_apply_approved_package(
                plan_payload=plan,
                approval_entries=[],
                writer=writer,
                pms="channex",
                exact_listing="demo-listing",
                exact_dates=["2026-12-01"],
                execution_id="exec-apply",
                after_snapshot_path="reports-private/after.json",
                generated_at="2026-06-22T12:10:00Z",
            )

        self.assertEqual(transport.calls, [])

    def test_write_apply_approved_package_outputs_aggregate_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self.make_plan(count=2)
            approval = approval_entry_from_plan(
                plan,
                approver="Example Owner",
                decision="approved",
                decided_at="2026-06-22T12:05:00Z",
            )
            writer, _transport = self.make_writer()
            result = build_operator_apply_approved_package(
                plan_payload=plan,
                approval_entries=[approval],
                writer=writer,
                pms="channex",
                exact_listing="demo-listing",
                exact_dates=[change["stay_date"] for change in plan["changes"]],
                execution_id="exec-apply",
                after_snapshot_path="reports-private/after.json",
                generated_at="2026-06-22T12:10:00Z",
            )

            package = write_operator_apply_approved_package(root / "apply", result)

            self.assertTrue((root / "apply" / "execution-summary.json").is_file())
            self.assertTrue((root / "apply" / "post-write-target-readback.csv").is_file())
            self.assertTrue((root / "apply" / "chunk-01-write-result.json").is_file())
            self.assertTrue((root / "apply" / "chunk-01-readback-verification.json").is_file())
            self.assertIn("Provider writes enabled: no", render_operator_apply_approved_text(package))


class OperatorCheckSyncTests(unittest.TestCase):
    def make_plan(self):
        prices = {
            "2026-12-24": "255",
            "2026-12-25": "265",
            "2026-12-26": "275",
            "2026-12-27": "285",
        }
        return {
            "schema_version": "ratelette.plan_envelope/v1",
            "id": "plan-sync",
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
                    "stay_date": stay_date,
                    "currency": "EUR",
                    "before_price": "240",
                    "after_price": price,
                    "delta": "15",
                    "delta_percent": "0.0625",
                    "reason": "airbnb-tip-objective",
                    "evidence_ref": f"screenshots/{stay_date}.png",
                    "risk_flags": [],
                }
                for stay_date, price in prices.items()
            ],
            "approvals": [],
        }

    def make_pricelabs_state(self):
        return {
            "schema_version": "ratelette.pricelabs.current_state/v1",
            "listing_id": "demo-listing",
            "pms": "channex",
            "observed_at": "2026-06-22T13:00:00Z",
            "source": "fixture",
            "items": [
                {"listing_id": "demo-listing", "stay_date": "2026-12-24", "currency": "EUR", "price": "255"},
                {"listing_id": "demo-listing", "stay_date": "2026-12-25", "currency": "EUR", "price": "240"},
                {"listing_id": "demo-listing", "stay_date": "2026-12-26", "currency": "EUR", "price": "275"},
                {"listing_id": "demo-listing", "stay_date": "2026-12-27", "currency": "EUR", "price": "285"},
            ],
            "snapshot": {
                "overrides": {
                    "overrides": [
                        {"date": "2026-12-24", "currency": "EUR", "price": "255", "price_type": "fixed"},
                        {"date": "2026-12-25", "currency": "EUR", "price": "265", "price_type": "fixed"},
                        {"date": "2026-12-26", "currency": "EUR", "price": "270", "price_type": "fixed"},
                        {"date": "2026-12-27", "currency": "EUR", "price": "285", "price_type": "fixed"},
                    ]
                }
            },
        }

    def make_nowistay_state(self):
        return {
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
                },
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-25",
                    "currency": "EUR",
                    "price": "240",
                    "available": True,
                    "min_stay": 1,
                },
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-26",
                    "currency": "EUR",
                    "price": "275",
                    "available": True,
                    "min_stay": 1,
                },
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-27",
                    "currency": "EUR",
                    "price": "285",
                    "available": False,
                    "min_stay": 1,
                    "raw_status": "blocked",
                },
            ],
        }

    def test_check_sync_classifies_synced_pending_mismatch_and_unavailable(self):
        result = build_operator_check_sync_package(
            plan_payload=self.make_plan(),
            pricelabs_state=self.make_pricelabs_state(),
            nowistay_state=self.make_nowistay_state(),
            generated_at="2026-06-22T13:10:00Z",
        )

        package = result.package
        self.assertEqual(package["schema_version"], OPERATOR_CHECK_SYNC_SCHEMA)
        self.assertFalse(package["writes_enabled"])
        self.assertFalse(package["provider_writes_enabled"])
        self.assertFalse(package["live_provider_call"])
        self.assertEqual(package["summary"]["targets"], 4)
        self.assertEqual(package["summary"]["synced"], 1)
        self.assertEqual(package["summary"]["pending"], 1)
        self.assertEqual(package["summary"]["mismatch"], 1)
        self.assertEqual(package["summary"]["unavailable"], 1)
        self.assertEqual(package["summary"]["pricelabs_overrides_match"], 3)
        self.assertEqual(package["summary"]["pricelabs_effective_match"], 3)
        self.assertEqual(package["summary"]["nowistay_ari_match"], 3)

        rows = {row["stay_date"]: row for row in package["rows"]}
        self.assertEqual(rows["2026-12-24"]["status"], "synced")
        self.assertEqual(rows["2026-12-25"]["status"], "pending")
        self.assertEqual(rows["2026-12-26"]["status"], "mismatch")
        self.assertEqual(rows["2026-12-27"]["status"], "unavailable")

    def test_write_check_sync_package_outputs_read_only_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = build_operator_check_sync_package(
                plan_payload=self.make_plan(),
                pricelabs_state=self.make_pricelabs_state(),
                nowistay_state=self.make_nowistay_state(),
                generated_at="2026-06-22T13:10:00Z",
            )

            package = write_operator_check_sync_package(root / "sync", result)

            self.assertTrue((root / "sync" / "sync-check-summary.json").is_file())
            self.assertTrue((root / "sync" / "target-sync-check.csv").is_file())
            self.assertTrue((root / "sync" / "target-pricelabs-effective-check.json").is_file())
            self.assertTrue((root / "sync" / "target-pricelabs-overrides-check.json").is_file())
            self.assertTrue((root / "sync" / "target-nowistay-ari-check.json").is_file())
            self.assertIn("Pending: 1", render_operator_check_sync_text(package))
            self.assertIn("2026-12-25", (root / "sync" / "target-sync-check.csv").read_text(encoding="utf-8"))

    def test_check_sync_refuses_write_enabled_plans(self):
        plan = self.make_plan()
        plan["writes_enabled"] = True

        with self.assertRaisesRegex(ValueError, "review-only plan"):
            build_operator_check_sync_package(
                plan_payload=plan,
                pricelabs_state=self.make_pricelabs_state(),
                nowistay_state=self.make_nowistay_state(),
                generated_at="2026-06-22T13:10:00Z",
            )


if __name__ == "__main__":
    unittest.main()

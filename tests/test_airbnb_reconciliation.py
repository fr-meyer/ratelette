import json
import unittest
from dataclasses import replace
from decimal import Decimal

from ratelette.airbnb_reconciliation import (
    FLAG_ABOVE_MAX,
    FLAG_BELOW_FLOOR,
    FLAG_MISSING_RANGE,
    STATUS_CANDIDATE_TARGET,
    STATUS_NEEDS_REVIEW,
    reconcile_airbnb_tips,
    render_airbnb_reconciliation_json,
)
from ratelette.evidence.airbnb import parse_price_tip_csv
from ratelette.ranges import PriceRange


class AirbnbReconciliationTests(unittest.TestCase):
    def make_range(self, **overrides):
        data = {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "currency": "EUR",
            "local_min": "180",
            "target": "240",
            "local_max": "320",
            "source": "manual",
            "evidence_ref": "review:1",
            "evidence_observed_at": "2026-06-20T09:00:00Z",
        }
        data.update(overrides)
        return PriceRange(**data)

    def tips(self, price_tip="240", date="2026-12-24"):
        return parse_price_tip_csv(f"date,price_tip,currency\n{date},{price_tip},EUR\n")

    def test_compatible_tip_becomes_candidate_target(self):
        report = reconcile_airbnb_tips(
            self.tips("250"),
            [self.make_range()],
            listing_id="demo-listing",
        )

        decision = report.decisions[0]
        self.assertEqual(decision.status, STATUS_CANDIDATE_TARGET)
        self.assertEqual(str(decision.candidate_target), "250")
        self.assertFalse(report.auto_follow_enabled)

    def test_below_floor_tip_remains_candidate_target_with_review_flag(self):
        report = reconcile_airbnb_tips(
            self.tips("170"),
            [self.make_range()],
            listing_id="demo-listing",
        )

        decision = report.decisions[0]
        self.assertEqual(decision.status, STATUS_CANDIDATE_TARGET)
        self.assertEqual(str(decision.candidate_target), "170")
        self.assertIn(FLAG_BELOW_FLOOR, decision.flags)

    def test_above_max_tip_remains_candidate_target_with_review_flag(self):
        report = reconcile_airbnb_tips(
            self.tips("350"),
            [self.make_range()],
            listing_id="demo-listing",
        )

        decision = report.decisions[0]
        self.assertEqual(decision.status, STATUS_CANDIDATE_TARGET)
        self.assertEqual(str(decision.candidate_target), "350")
        self.assertIn(FLAG_ABOVE_MAX, decision.flags)

    def test_foreign_tip_retains_its_currency_and_is_not_compared_to_local_bounds(self):
        tips = parse_price_tip_csv("date,price_tip,currency\n2026-12-24,350,USD\n")
        report = reconcile_airbnb_tips(tips, [self.make_range()], listing_id="demo-listing")

        decision, = report.as_dict()["decisions"]
        self.assertEqual(decision["status"], STATUS_NEEDS_REVIEW)
        self.assertIn("currency-mismatch", decision["flags"])
        self.assertNotIn(FLAG_ABOVE_MAX, decision["flags"])
        self.assertIsNone(decision["candidate_target"])
        self.assertEqual((decision["price_tip"], decision["currency"]), ("350", "USD"))
        self.assertEqual(decision["evidence"]["currency"], "USD")
        self.assertEqual(decision["range"]["currency"], "EUR")

    def test_direct_invalid_tip_amounts_cannot_bypass_import_validation(self):
        tip, = self.tips()
        for amount in ("0", "-1", "Infinity", "NaN"):
            with self.subTest(amount=amount), self.assertRaisesRegex(ValueError, "finite and positive"):
                reconcile_airbnb_tips(
                    [replace(tip, price_tip=Decimal(amount))], [self.make_range()], listing_id="demo-listing"
                )

    def test_missing_range_needs_review(self):
        report = reconcile_airbnb_tips(
            self.tips("250", date="2026-12-25"),
            [self.make_range()],
            listing_id="demo-listing",
        )

        self.assertEqual(report.decisions[0].status, STATUS_NEEDS_REVIEW)
        self.assertIn(FLAG_MISSING_RANGE, report.decisions[0].flags)

    def test_json_report_is_versioned(self):
        report = reconcile_airbnb_tips(
            self.tips("250"),
            [self.make_range()],
            listing_id="demo-listing",
        )

        payload = json.loads(render_airbnb_reconciliation_json(report))

        self.assertEqual(payload["schema_version"], "ratelette.airbnb_tip_reconciliation/v1")
        self.assertFalse(payload["auto_follow_enabled"])
        self.assertEqual(payload["summary"]["counts"][STATUS_CANDIDATE_TARGET], 1)


if __name__ == "__main__":
    unittest.main()

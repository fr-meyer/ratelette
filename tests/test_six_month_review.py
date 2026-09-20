import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from ratelette.six_month_review import (
    ACTION_FIXED_TIP_ALREADY_SET,
    ACTION_FIXED_TIP_CANDIDATE,
    ACTION_HOLD,
    ACTION_MINMAX_ONLY_CANDIDATE,
    SixMonthReview,
    WRITE_SHAPE_FIXED_FINAL,
    WRITE_SHAPE_MINMAX_ONLY,
    build_six_month_review,
    load_airbnb_tips_file,
    load_local_ranges_file,
    render_six_month_review_whatsapp,
    write_six_month_review_package,
)


LISTING_ID = "demo-listing"


class SixMonthReviewTests(unittest.TestCase):
    def pricelabs_state(self):
        return {
            "items": [
                {"stay_date": "2026-07-11", "currency": "EUR", "price": "91"},
                {"stay_date": "2026-07-12", "currency": "EUR", "price": "100"},
                {"stay_date": "2026-07-13", "currency": "EUR", "price": "95"},
                {"stay_date": "2026-07-14", "currency": "EUR", "price": "100"},
            ],
            "snapshot": {
                "overrides": {
                    "overrides": [
                        {
                            "date": "2026-07-11",
                            "currency": "EUR",
                            "price": "91",
                            "price_type": "fixed",
                            "min_price": "90",
                            "max_price": "150",
                        },
                        {
                            "date": "2026-07-12",
                            "currency": "EUR",
                            "price": "100",
                            "price_type": "fixed",
                            "min_price": "90",
                            "max_price": "150",
                        },
                        {
                            "date": "2026-07-13",
                            "currency": "EUR",
                            "min_price": "80",
                            "max_price": "120",
                        },
                        {
                            "date": "2026-07-14",
                            "currency": "EUR",
                            "min_price": "90",
                            "max_price": "140",
                        },
                    ]
                }
            },
        }

    def nowistay_state(self):
        return {
            "items": [
                {"stay_date": "2026-07-11", "available": True, "min_stay": 2},
                {"stay_date": "2026-07-12", "available": True, "min_stay": 2},
                {"stay_date": "2026-07-13", "available": True, "min_stay": 2},
                {"stay_date": "2026-07-14", "available": False, "raw_status": "Booked"},
            ]
        }

    def ranges(self, tmp_path):
        path = tmp_path / "ranges.csv"
        path.write_text(
            "date,proposed_local_min_eur,proposed_target_eur,proposed_high_eur\n"
            "2026-07-11,90,120,150\n"
            "2026-07-12,90,120,150\n"
            "2026-07-13,90,120,140\n"
            "2026-07-14,90,120,140\n",
            encoding="utf-8",
        )
        return load_local_ranges_file(path, listing_id=LISTING_ID)

    def tips(self, tmp_path):
        path = tmp_path / "tips.csv"
        path.write_text(
            "date,price_tip,currency,captured_at,screenshot_ref,note\n"
            "2026-07-11,91,EUR,2026-07-10T12:00:00Z,shot#1,already set\n"
            "2026-07-12,95,EUR,2026-07-10T12:00:00Z,shot#2,new tip\n",
            encoding="utf-8",
        )
        return load_airbnb_tips_file(path)

    def test_classifies_tip_minmax_and_booked_dates(self):
        with self.subTest("classification"), self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )

        by_date = {item.stay_date.isoformat(): item for item in review.items}
        self.assertEqual(by_date["2026-07-11"].action, ACTION_FIXED_TIP_ALREADY_SET)
        self.assertEqual(by_date["2026-07-12"].action, ACTION_FIXED_TIP_CANDIDATE)
        self.assertEqual(by_date["2026-07-12"].write_shape, WRITE_SHAPE_FIXED_FINAL)
        self.assertEqual(str(by_date["2026-07-12"].proposed_price), "95")
        self.assertEqual(by_date["2026-07-13"].action, ACTION_MINMAX_ONLY_CANDIDATE)
        self.assertEqual(by_date["2026-07-13"].write_shape, WRITE_SHAPE_MINMAX_ONLY)
        self.assertIsNone(by_date["2026-07-13"].proposed_price)
        self.assertEqual(str(by_date["2026-07-13"].proposed_min_price), "90")
        self.assertEqual(str(by_date["2026-07-13"].proposed_max_price), "140")
        self.assertEqual(by_date["2026-07-14"].action, ACTION_HOLD)
        self.assertIn("closed-or-booked", by_date["2026-07-14"].flags)

        payload = review.as_dict()
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["summary"]["counts"][ACTION_FIXED_TIP_ALREADY_SET], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_FIXED_TIP_CANDIDATE], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_MINMAX_ONLY_CANDIDATE], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_HOLD], 1)

        approval = review.approval_package()
        self.assertFalse(approval["provider_writes_enabled"])
        self.assertEqual(approval["summary"]["fixed_tip_candidates"], 1)
        self.assertEqual(approval["summary"]["minmax_only_candidates"], 1)

    def test_renders_human_readable_whatsapp_summary(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )

        message = render_six_month_review_whatsapp(review, approval_package_path="/tmp/approval-package.json")

        self.assertIn("*Ratelette — Six-month review*", message)
        self.assertIn("*Needs approval*", message)
        self.assertIn("• Fixed Airbnb-tip prices: 1", message)
        self.assertIn("  - 2026-07-12: €95", message)
        self.assertIn("  - 2026-07-13: €90–€140", message)
        self.assertIn("*Why dates are held*", message)
        self.assertIn("• Closed/booked date: 1", message)
        self.assertIn("writes_enabled=false and provider_writes_enabled=false", message)
        self.assertIn("Approval package: /tmp/approval-package.json", message)
        self.assertNotIn(r"\n", message)
        self.assertGreater(len(message.splitlines()), 10)

    def test_whatsapp_summary_fails_closed_when_write_flags_are_not_false(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )
        unsafe_payload = review.as_dict()
        unsafe_payload["writes_enabled"] = True

        with patch.object(SixMonthReview, "as_dict", return_value=unsafe_payload):
            with self.assertRaisesRegex(ValueError, "requires writes_enabled=false"):
                render_six_month_review_whatsapp(review)

    def test_whatsapp_summary_counts_and_bounds_all_hold_categories(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )
        held_items = [
            replace(
                review.items[0],
                stay_date=review.start_date + timedelta(days=index),
                action=f"future-{index}-hold",
                reason=f"reason-{index}",
            )
            for index in range(10)
        ]
        held_review = replace(review, end_date=review.start_date + timedelta(days=9), items=held_items)

        message = render_six_month_review_whatsapp(held_review)

        self.assertIn("• Held dates: 10", message)
        self.assertIn("• Other hold reasons: 2 categories / 2 dates; see review package", message)
        self.assertNotIn("• Reason 8: 1", message)
        self.assertNotIn("• Reason 9: 1", message)

    def test_whatsapp_summary_rejects_naive_generated_at(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )
        naive_review = replace(review, generated_at=review.generated_at.replace(tzinfo=None))

        with self.assertRaisesRegex(ValueError, "must include a timezone"):
            render_six_month_review_whatsapp(naive_review)

    def test_write_package_exposes_whatsapp_summary_artifact(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )
            output_dir = tmp / "review"
            result = write_six_month_review_package(output_dir, review)

            whatsapp_path = output_dir / "six-month-review-whatsapp.txt"
            self.assertEqual(result["outputs"]["whatsapp_summary"], str(whatsapp_path.resolve()))
            self.assertEqual(result["outputs"]["review_json"], str((output_dir / "six-month-review.json").resolve()))
            self.assertIn("*Ratelette — Six-month review*", whatsapp_path.read_text(encoding="utf-8"))

    def test_write_package_preserves_existing_artifacts_when_validation_fails(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="987654",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-14",
                generated_at="2026-07-11T10:00:00Z",
            )
            invalid_review = replace(review, generated_at=review.generated_at.replace(tzinfo=None))
            output_dir = tmp / "review"
            output_dir.mkdir()
            existing_artifacts = {
                "six-month-review.json": "existing review\n",
                "approval-package.json": "existing approval\n",
                "six-month-review.md": "existing markdown\n",
                "six-month-review-whatsapp.txt": "existing WhatsApp summary\n",
            }
            for filename, content in existing_artifacts.items():
                (output_dir / filename).write_text(content, encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "must include a timezone"):
                write_six_month_review_package(output_dir, invalid_review)

            for filename, content in existing_artifacts.items():
                self.assertEqual((output_dir / filename).read_text(encoding="utf-8"), content)

    def tmpdir(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        class TemporaryPath:
            def __enter__(self):
                self._context = TemporaryDirectory()
                return Path(self._context.__enter__())

            def __exit__(self, exc_type, exc, tb):
                return self._context.__exit__(exc_type, exc, tb)

        return TemporaryPath()


if __name__ == "__main__":
    unittest.main()

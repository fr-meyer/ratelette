import unittest

from ratelette.six_month_review import (
    ACTION_FIXED_TIP_ALREADY_SET,
    ACTION_FIXED_TIP_CANDIDATE,
    ACTION_HOLD,
    ACTION_MINMAX_ONLY_CANDIDATE,
    WRITE_SHAPE_FIXED_FINAL,
    WRITE_SHAPE_MINMAX_ONLY,
    build_six_month_review,
    load_airbnb_tips_file,
    load_local_ranges_file,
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

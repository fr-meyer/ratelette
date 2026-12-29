import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal

from ratelette.pricelabs_writer import override_row_has_fixed_final_price
from ratelette.six_month_review import (
    ACTION_FIXED_FINAL_HOLD,
    ACTION_FIXED_TIP_ALREADY_SET,
    ACTION_MINMAX_ONLY_CANDIDATE,
    WRITE_SHAPE_MINMAX_ONLY,
    AirbnbTipState,
    ApprovalPackageValidationError,
    LocalRangeState,
    build_six_month_review,
)


class ReviewPopulatedOverrideTests(unittest.TestCase):
    def review(self, fields, *, tip=None, listing=None, calendar=None):
        day = date(2027, 3, 18)
        scope = {"listing_id": "demo", "property_id": "987654"}
        row = {"date": day.isoformat(), "currency": "EUR", "min_price": 80, "max_price": 140, **fields}
        return build_six_month_review(
            **scope, pms="demo-pms", start_date=day, end_date=day,
            generated_at="2027-03-01T00:00:00Z",
            pricelabs_state={
                **scope, "pms": "demo-pms",
                "items": [{"stay_date": day.isoformat(), "price": 115, "currency": "EUR", **(listing or {})}],
                "snapshot": {"overrides": {"overrides": [row]}},
            },
            nowistay_state={**scope, "items": [{"stay_date": day.isoformat(), "available": True, **(calendar or {})}]},
            local_ranges=[LocalRangeState("demo", day, "EUR", Decimal(90), Decimal(120),
                                          Decimal(150), "sample", "band")],
            airbnb_tips=[] if tip is None else [AirbnbTipState(day, Decimal(tip), "EUR", "sample")],
        )

    def test_open_flag_or_later_override_cannot_hide_closure_evidence(self):
        for options in (
            {"listing": {"reason": "Booked"}}, {"listing": {"price": -1}},
            {"calendar": {"raw_status": "inactive"}}, {"calendar": {"raw_status": "stop-sell"}},
            {"calendar": {"raw_status": "stopped"}}, {"calendar": {"stopSell": True}},
            {"calendar": {"raw_status": "open", "status": "Booked"}},
        ):
            for tip in (None, 115):
                with self.subTest(options=options, tip=tip):
                    review = self.review({"reason": "updated limits"}, tip=tip, **options)
                    self.assertIsNone(review.items[0].write_shape)
                    self.assertEqual(review.approval_package()["candidates"], [])

    def test_conflicting_dates_never_move_an_override_away_from_its_stay(self):
        for field in ("stay_date", "day"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "conflicting review date"):
                self.review({field: "2027-03-19", "price": 120, "price_type": "fixed"})

    def test_nonzero_override_in_any_field_blocks_minmax_and_package(self):
        for fields in (
            {"price": 115},
            {"price": "115.00", "price_type": " "},
            {"final_price": 115, "price_type": "unknown"},
            {"listing_price": "115"},
            {"price": 0, "final_price": 115},
            {"price": "0.00", "final_price": 0, "listing_price": 115},
            {"price": 115, "final_price": 116, "listing_price": 117},
        ):
            with self.subTest(fields=fields):
                self.assertTrue(override_row_has_fixed_final_price(fields))
                review = self.review(fields)
                item, = review.items
                self.assertEqual(item.action, ACTION_FIXED_FINAL_HOLD)
                self.assertIsNone(item.write_shape)
                self.assertEqual(review.approval_package()["candidates"], [])
                state = item.pricelabs.as_dict()
                for key in ("price", "final_price", "listing_price"):
                    if key in fields:
                        self.assertEqual(state["override_" + key], str(fields[key]))
                bad = replace(item, action=ACTION_MINMAX_ONLY_CANDIDATE, write_shape=WRITE_SHAPE_MINMAX_ONLY)
                with self.assertRaises(ApprovalPackageValidationError):
                    replace(review, items=[bad]).approval_package()

    def test_zero_placeholders_and_effective_listing_price_do_not_block_minmax(self):
        for fields in (
            {},
            {"price": 0, "price_type": "fixed"},
            {"price": "0.00", "final_price": 0, "listing_price": "0"},
            {"price": None, "final_price": "  ", "listing_price": ""},
        ):
            with self.subTest(fields=fields):
                self.assertFalse(override_row_has_fixed_final_price(fields))
                review = self.review(fields)
                self.assertEqual(review.items[0].action, ACTION_MINMAX_ONLY_CANDIDATE)
                self.assertEqual(review.approval_package()["summary"]["clean_minmax_only_candidates"], 1)

    def test_matching_tip_requires_explicit_unambiguous_fixed_override(self):
        for fields in (
            {"price": 115},
            {"price": 115, "price_type": "unknown"},
            {"final_price": 115},
            {"price": 115, "price_type": "fixed", "listing_price": 116},
        ):
            with self.subTest(fields=fields):
                item, = self.review(fields, tip=115).items
                self.assertNotEqual(item.action, ACTION_FIXED_TIP_ALREADY_SET)
                self.assertNotEqual(item.action, ACTION_MINMAX_ONLY_CANDIDATE)
        fields = {"price": 115, "price_type": "FIXED", "final_price": "115.00", "listing_price": 0}
        self.assertEqual(self.review(fields, tip=115).items[0].action, ACTION_FIXED_TIP_ALREADY_SET)

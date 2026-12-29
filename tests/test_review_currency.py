from dataclasses import replace
from datetime import date
from decimal import Decimal
import unittest

from ratelette.pricelabs_refresh import normalize_pricelabs_snapshot
from ratelette.six_month_review import (
    ACTION_FIXED_TIP_ALREADY_SET, ACTION_FIXED_TIP_CANDIDATE, ACTION_HOLD,
    ACTION_MINMAX_ONLY_CANDIDATE, AirbnbTipState, ApprovalPackageValidationError,
    LocalRangeState, build_six_month_review,
)


class ReviewCurrencyTests(unittest.TestCase):
    day = date(2030, 4, 10)

    def review(self, *, band="EUR", tip=None, override=None, nowistay=None, available=True, snapshot=None,
               prices=None):
        row = {"stay_date": self.day.isoformat(), "price": "110", "currency": "EUR"}
        if snapshot is None:
            snapshot = {"overrides": [{"date": row["stay_date"], **override}]} if override else {}
        calendar = {"stay_date": row["stay_date"], "available": available, "currency": nowistay}
        return build_six_month_review(
            listing_id="demo", pms="channex", property_id="987654",
            start_date=self.day, end_date=self.day,
            pricelabs_state=prices or {"listing_id": "demo", "property_id": "987654", "pms": "channex",
                                       "items": [row], "snapshot": snapshot},
            nowistay_state={"listing_id": "demo", "property_id": "987654", "items": [calendar]},
            local_ranges=[LocalRangeState("demo", self.day, band, Decimal(90), Decimal(110),
                                          Decimal(130), "synthetic", "local-range")],
            airbnb_tips=[] if tip is None else [AirbnbTipState(self.day, Decimal(110), tip, "synthetic")],
        )

    def test_conflicts_never_create_candidates_or_claim_a_fixed_tip_is_set(self):
        for options in [
            {"band": "USD"}, {"tip": ""}, {"tip": "USD"}, {"tip": "EUR", "band": "USD"},
            {"tip": "USD", "override": {"price": 110, "price_type": "fixed"}},
            {"nowistay": "USD"}, {"tip": "USD", "band": "USD"},
        ]:
            with self.subTest(**options):
                review = self.review(**options)
                item, = review.items
                self.assertEqual((item.action, item.reason), (ACTION_HOLD, "incompatible-currency"))
                self.assertIsNone(item.write_shape)
                self.assertIsNone(item.proposed_price)
                self.assertIsNone(item.proposed_min_price)
                self.assertEqual(review.approval_package()["candidates"], [])

    def test_normalization_default_cannot_mask_listing_currency(self):
        listing = {"id": "demo", "pms": "channex", "currency": "USD"}
        daily = {"date": self.day.isoformat(), "price": 110}
        for detail in (listing, {"listings": [listing]}):
            with self.subTest(detail=detail):
                prices = normalize_pricelabs_snapshot(
                    {"listing_detail": detail, "listing_prices": [{"data": [daily]}]},
                    listing_id="demo", property_id="987654", pms="channex",
                    observed_at="2030-04-09T12:00:00Z", default_currency="EUR",
                ).as_dict()
                self.assertEqual(prices["items"][0]["currency"], "EUR")
                with self.assertRaisesRegex(ValueError, "conflicting review currencies"):
                    self.review(prices=prices)

    def test_normalized_price_wrappers_preserve_row_and_parent_scope(self):
        daily = {"date": self.day.isoformat(), "price": 110}

        def review_wrapped(wrapper, entry):
            prices = normalize_pricelabs_snapshot(
                {"listing_detail": {"id": "demo", "currency": "EUR"},
                 "listing_prices": {wrapper: [entry]}},
                listing_id="demo", property_id="987654", pms="channex",
                observed_at="2030-04-09T12:00:00Z", default_currency="EUR",
            ).as_dict()
            return self.review(prices=prices)

        for wrapper in ("data", "results"):
            for entry in (
                {**daily, "listing_id": "other"},
                {**daily, "currency": "USD"},
                {**daily, "currency": "EUR", "currency_code": "USD"},
                {"listing_id": "other", "prices": [daily]},
                {"property_id": "other", "prices": [daily]},
                {"currency": "USD", "prices": [daily]},
            ):
                with self.subTest(wrapper=wrapper, entry=entry), self.assertRaises(ValueError):
                    review_wrapped(wrapper, entry)
            with self.subTest(wrapper=wrapper, compatible=True):
                review = review_wrapped(wrapper, {
                    "property_id": "987654", "currency": "eur",
                    "prices": [{**daily, "listing_id": "demo", "currency": "EUR"}],
                })
                self.assertEqual(review.items[0].action, ACTION_MINMAX_ONLY_CANDIDATE)
                self.assertEqual(len(review.approval_package()["candidates"]), 1)

    def test_listing_and_price_group_currency_must_be_unambiguous(self):
        for snapshot in (
            {"listing_detail": {"listings": []}},
            {"listing_detail": {"listings": [{}, {}]}},
            {"listing_detail": {"listings": [None]}},
            {"listing_detail": {"currency_code": "USD"}},
            {"listing_prices": {"data": [{"currency": "USD", "prices": []}]}},
            {"listing": {"currency": "EUR", "currency_code": "USD"}},
            {"currency_code": "USD"},
        ):
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                self.review(snapshot=snapshot)
        snapshot = {"listing_detail": {"listings": [{"currency": "eur"}]}}
        self.assertEqual(self.review(snapshot=snapshot).items[0].action, ACTION_MINMAX_ONLY_CANDIDATE)

    def test_override_cannot_replace_the_currency_of_the_listing_price(self):
        for key in ("currency", "currency_code"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "conflicting review currencies"):
                self.review(override={key: "USD", "min_price": 80})

    def test_compatible_codes_and_omitted_optional_currency(self):
        self.assertEqual(self.review(band="eur").items[0].action, ACTION_MINMAX_ONLY_CANDIDATE)
        self.assertEqual(self.review(tip="eur").items[0].action, ACTION_FIXED_TIP_CANDIDATE)
        review = self.review(tip="EUR", override={"currency": "eur", "price_type": "fixed", "price": 110})
        self.assertEqual(review.items[0].action, ACTION_FIXED_TIP_ALREADY_SET)

    def test_package_rechecks_a_replaced_candidate(self):
        review = self.review()
        item, = review.items
        candidate = replace(item, local_range=replace(item.local_range, currency="USD"))
        with self.assertRaises(ApprovalPackageValidationError):
            replace(review, items=[candidate]).approval_package()

    def test_ambiguous_or_duplicate_rows_cannot_hide_a_price_or_currency(self):
        fixed = {"date": self.day.isoformat(), "price": "110"}
        empty = {"date": self.day.isoformat(), "price": 0}
        for rows in ([fixed, empty], {"overrides": [empty], "data": [fixed]},
                     {"currency": "USD", "overrides": [empty]}, [None]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.review(snapshot={"overrides": rows})

    def test_unknown_availability_is_held(self):
        review = self.review(available=None)
        self.assertEqual(review.items[0].action, ACTION_HOLD)
        self.assertEqual(review.approval_package()["candidates"], [])

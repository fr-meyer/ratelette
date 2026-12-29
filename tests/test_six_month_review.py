import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from ratelette.six_month_review import (
    ACTION_FIXED_FINAL_HOLD,
    ACTION_FIXED_TIP_ALREADY_SET,
    ACTION_FIXED_TIP_CANDIDATE,
    ACTION_HOLD,
    ACTION_MINMAX_ONLY_CANDIDATE,
    WRITE_SHAPE_FIXED_FINAL,
    WRITE_SHAPE_MINMAX_ONLY,
    ApprovalPackageValidationError,
    LocalRangeState,
    NowistayDateState,
    PriceLabsDateState,
    SixMonthReview,
    SixMonthReviewItem,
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
            "listing_id": LISTING_ID,
            "property_id": "demo-property",
            "pms": "channex",
            "items": [
                {"stay_date": "2026-07-11", "currency": "EUR", "price": "91"},
                {"stay_date": "2026-07-12", "currency": "EUR", "price": "100"},
                {"stay_date": "2026-07-13", "currency": "EUR", "price": "95"},
                {"stay_date": "2026-07-14", "currency": "EUR", "price": "100"},
                {"stay_date": "2026-07-15", "currency": "EUR", "price": "108"},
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
                        {
                            "date": "2026-07-15",
                            "currency": "EUR",
                            "price": "108",
                            "price_type": "fixed",
                            "min_price": "100",
                            "max_price": "165",
                            "reason": "Ratelette approved minmax correction 012345abcdef - local range 100/120/165",
                        },
                    ]
                }
            },
        }

    def nowistay_state(self):
        return {
            "listing_id": LISTING_ID,
            "property_id": "demo-property",
            "items": [
                {"stay_date": "2026-07-11", "available": True, "min_stay": 2},
                {"stay_date": "2026-07-12", "available": True, "min_stay": 2},
                {"stay_date": "2026-07-13", "available": True, "min_stay": 2},
                {"stay_date": "2026-07-14", "available": False, "raw_status": "Booked"},
                {"stay_date": "2026-07-15", "available": True, "min_stay": 2},
            ]
        }

    def ranges(self, tmp_path):
        path = tmp_path / "ranges.csv"
        path.write_text(
            "date,proposed_local_min_eur,proposed_target_eur,proposed_high_eur\n"
            "2026-07-11,90,120,150\n"
            "2026-07-12,90,120,150\n"
            "2026-07-13,90,120,140\n"
            "2026-07-14,90,120,140\n"
            "2026-07-15,115,125,170\n",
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
                property_id="demo-property",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-15",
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
        self.assertEqual(by_date["2026-07-15"].action, ACTION_FIXED_FINAL_HOLD)
        self.assertIsNone(by_date["2026-07-15"].write_shape)
        self.assertIn("existing-fixed-final-price-without-current-airbnb-tip", by_date["2026-07-15"].flags)
        self.assertIn("no-airbnb-tip-provenance-in-pricelabs-note", by_date["2026-07-15"].flags)

        payload = review.as_dict()
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["summary"]["counts"][ACTION_FIXED_TIP_ALREADY_SET], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_FIXED_TIP_CANDIDATE], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_MINMAX_ONLY_CANDIDATE], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_HOLD], 1)
        self.assertEqual(payload["summary"]["counts"][ACTION_FIXED_FINAL_HOLD], 1)

        approval = review.approval_package()
        self.assertFalse(approval["provider_writes_enabled"])
        self.assertEqual(approval["summary"]["fixed_tip_candidates"], 1)
        self.assertEqual(approval["summary"]["minmax_only_candidates"], 1)
        self.assertEqual(approval["summary"]["clean_minmax_only_candidates"], 1)

    def test_renders_human_readable_whatsapp_summary(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="demo-property",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=self.tips(tmp),
                start_date="2026-07-11",
                end_date="2026-07-15",
                generated_at="2026-07-11T10:00:00Z",
            )

        message = render_six_month_review_whatsapp(review, approval_package_path="/tmp/approval-package.json")

        self.assertEqual(message.splitlines()[0], "*Ratelette — Six-month review*")
        self.assertNotIn(LISTING_ID, message)
        self.assertNotIn("demo-property", message)
        self.assertIn("*Needs approval*", message)
        self.assertIn("• Fixed Airbnb-tip prices: 1", message)
        self.assertIn("  - 2026-07-12: €95", message)
        self.assertIn("  - 2026-07-13: €90–€140", message)
        self.assertIn("*Why dates are held*", message)
        self.assertIn("• Closed/booked date: 1", message)
        self.assertIn("• Existing fixed price without Airbnb-tip provenance: 1", message)
        self.assertIn("writes_enabled=false and provider_writes_enabled=false", message)
        self.assertIn("Approval package: /tmp/approval-package.json", message)
        self.assertNotIn(r"\n", message)
        self.assertGreater(len(message.splitlines()), 10)

    def test_whatsapp_summary_fails_closed_when_write_flags_are_not_false(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="demo-property",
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
                property_id="demo-property",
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
                property_id="demo-property",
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
                property_id="demo-property",
                pms="channex",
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
            for name in ("six-month-review.json", "approval-package.json"):
                self.assertEqual(json.loads((output_dir / name).read_text())["pms"], "channex")

            whatsapp_path = output_dir / "six-month-review-whatsapp.txt"
            self.assertEqual(result["outputs"]["whatsapp_summary"], str(whatsapp_path.resolve()))
            self.assertEqual(result["outputs"]["review_json"], str((output_dir / "six-month-review.json").resolve()))
            self.assertIn("*Ratelette — Six-month review*", whatsapp_path.read_text(encoding="utf-8"))

    def test_newer_airbnb_tip_supersedes_older_fixed_tip_for_same_date(self):
        with self.tmpdir() as tmp:
            tips_path = tmp / "tips.csv"
            tips_path.write_text(
                "date,price_tip,currency,captured_at,screenshot_ref,note\n"
                "2026-07-12,95,EUR,2026-07-13T12:00:00Z,shot#new,newer tip\n"
                "2026-07-12,100,EUR,2026-07-10T12:00:00Z,shot#old,older fixed tip\n",
                encoding="utf-8",
            )
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="demo-property",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=load_airbnb_tips_file(tips_path),
                start_date="2026-07-12",
                end_date="2026-07-12",
                generated_at="2026-07-13T13:00:00Z",
            )

        item = review.items[0]
        self.assertEqual(item.action, ACTION_FIXED_TIP_CANDIDATE)
        self.assertEqual(item.write_shape, WRITE_SHAPE_FIXED_FINAL)
        self.assertEqual(str(item.proposed_price), "95")
        self.assertEqual(item.airbnb_tip.evidence_ref, "shot#new")

        payload = review.as_dict()
        self.assertEqual(payload["summary"]["counts"][ACTION_FIXED_TIP_CANDIDATE], 1)
        approval = review.approval_package()
        self.assertFalse(approval["provider_writes_enabled"])
        self.assertEqual(approval["summary"]["fixed_tip_candidates"], 1)
        self.assertEqual(approval["summary"]["minmax_only_candidates"], 0)
        self.assertEqual(approval["summary"]["clean_minmax_only_candidates"], 0)

    def test_conflicting_latest_tips_hold_the_date_in_either_order_before_export(self):
        first = "2026-07-11,115,EUR,2026-07-10T12:00:00Z,shot#1"
        second = "2026-07-11,145,EUR,2026-07-10T14:00:00+02:00,shot#2"
        newer = "2026-07-11,130,EUR,2026-07-10T12:01:00Z,shot#3"
        with self.tmpdir() as tmp:
            def review(*rows):
                path = tmp / "tips.csv"
                path.write_text("date,price_tip,currency,captured_at,screenshot_ref\n" + "\n".join(rows))
                return build_six_month_review(
                    listing_id=LISTING_ID, property_id="demo-property",
                    pricelabs_state=self.pricelabs_state(), nowistay_state=self.nowistay_state(),
                    local_ranges=self.ranges(tmp), airbnb_tips=load_airbnb_tips_file(path),
                    start_date="2026-07-11", end_date="2026-07-11",
                )

            for n, rows in enumerate(((first, second), (second, first))):
                with self.subTest(rows=rows):
                    result = review(*rows)
                    item, = result.items
                    self.assertEqual((item.action, item.reason), (ACTION_HOLD, "conflicting-airbnb-tips"))
                    self.assertIsNone(item.proposed_price)
                    self.assertEqual({t.price_tip for t in item.conflicting_tips}, {115, 145})
                    output = tmp / f"conflict-{n}"
                    write_six_month_review_package(output, result)
                    self.assertEqual(json.loads((output / "approval-package.json").read_text())["candidates"], [])
            self.assertEqual(review(first, first).items[0].proposed_price, Decimal(115))
            self.assertEqual(review(first, newer, second).items[0].proposed_price, Decimal(130))

    def test_tip_and_range_imports_reject_another_listing_before_discarding_scope(self):
        with self.tmpdir() as tmp:
            for name, text in (
                ("tips.csv", "date,price_tip,currency,listing_id\n2026-07-11,115,EUR,other\n"),
                ("tips.json", '{"listing_id":"other","price_tips":[]}'),
                ("tips.json", '[{"listingId":"other","date":"2026-07-11","price_tip":115}]'),
            ):
                (tmp / name).write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "listing mismatch"):
                    load_airbnb_tips_file(tmp / name, listing_id=LISTING_ID)
            (tmp / "bands.json").write_text('{"listing_id":"other","ranges":[]}')
            with self.assertRaisesRegex(ValueError, "listing mismatch"):
                load_local_ranges_file(tmp / "bands.json", listing_id=LISTING_ID)

    def test_later_undated_airbnb_tip_supersedes_timestamped_earlier_row(self):
        with self.tmpdir() as tmp:
            tips_path = tmp / "tips.csv"
            tips_path.write_text(
                "date,price_tip,currency,captured_at,screenshot_ref,note\n"
                "2026-07-12,100,EUR,2026-07-10T12:00:00Z,shot#dated,earlier timestamped row\n"
                "2026-07-12,95,EUR,,shot#undated,later legacy row\n",
                encoding="utf-8",
            )
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="demo-property",
                pricelabs_state=self.pricelabs_state(),
                nowistay_state=self.nowistay_state(),
                local_ranges=self.ranges(tmp),
                airbnb_tips=load_airbnb_tips_file(tips_path),
                start_date="2026-07-12",
                end_date="2026-07-12",
                generated_at="2026-07-13T13:00:00Z",
            )

        item = review.items[0]
        self.assertEqual(item.action, ACTION_FIXED_TIP_CANDIDATE)
        self.assertEqual(str(item.proposed_price), "95")
        self.assertEqual(item.airbnb_tip.evidence_ref, "shot#undated")
        self.assertIsNone(item.airbnb_tip.captured_at)

    def test_regression_135_split_excludes_existing_fixed_final_from_minmax_package(self):
        start_date = "2026-07-01"
        dates = [f"2026-{month:02d}-{day:02d}" for month, day in month_days(135, start_month=7)]
        fixed_airbnb_dates = set(dates[:61])
        fixed_no_airbnb_dates = set(dates[61:64])
        clean_dates = set(dates[64:])
        pricelabs_overrides = []
        for stay_date in dates:
            row = {"date": stay_date, "currency": "EUR", "min_price": "90", "max_price": "150"}
            if stay_date in fixed_airbnb_dates:
                row.update(
                    {
                        "price": "110",
                        "price_type": "fixed",
                        "reason": "Ratelette screenshot-backed Airbnb tip objective",
                    }
                )
            elif stay_date in fixed_no_airbnb_dates:
                row.update(
                    {
                        "price": "115",
                        "price_type": "fixed",
                        "reason": "Ratelette clear New Final Price; keep local min/max; no Airbnb tip",
                    }
                )
            pricelabs_overrides.append(row)
        pricelabs_state = {
            "listing_id": LISTING_ID,
            "items": [{"stay_date": stay_date, "currency": "EUR", "price": "100"} for stay_date in dates],
            "snapshot": {"overrides": {"overrides": pricelabs_overrides}},
        }
        nowistay_state = {
            "listing_id": LISTING_ID,
            "items": [{"stay_date": stay_date, "available": True} for stay_date in dates],
        }
        ranges = [
            LocalRangeState(
                listing_id=LISTING_ID,
                stay_date=stay_date_from_text(stay_date),
                currency="EUR",
                local_min=Decimal("100"),
                target=Decimal("120"),
                local_max=Decimal("160"),
                evidence_ref=f"fixture:{stay_date}",
                source="fixture",
            )
            for stay_date in dates
        ]

        review = build_six_month_review(
            listing_id=LISTING_ID,
            pricelabs_state=pricelabs_state,
            nowistay_state=nowistay_state,
            local_ranges=ranges,
            start_date=start_date,
            end_date=dates[-1],
            generated_at="2026-07-01T00:00:00Z",
        )

        counts = review.as_dict()["summary"]["counts"]
        self.assertEqual(counts[ACTION_FIXED_FINAL_HOLD], 64)
        self.assertEqual(counts[ACTION_MINMAX_ONLY_CANDIDATE], 71)
        by_date = {item.stay_date.isoformat(): item for item in review.items}
        self.assertEqual(
            sum(1 for stay_date in fixed_airbnb_dates if "airbnb-tip-provenance-in-pricelabs-note" in by_date[stay_date].flags),
            61,
        )
        self.assertEqual(
            sum(
                1
                for stay_date in fixed_no_airbnb_dates
                if "no-airbnb-tip-provenance-in-pricelabs-note" in by_date[stay_date].flags
            ),
            3,
        )
        self.assertTrue(all(by_date[stay_date].action == ACTION_MINMAX_ONLY_CANDIDATE for stay_date in clean_dates))

        approval = review.approval_package()
        self.assertEqual(approval["summary"]["total_candidates"], 71)
        self.assertEqual(approval["summary"]["minmax_only_candidates"], 71)
        self.assertFalse(
            any(
                candidate["pricelabs"]["override_price"] is not None
                and candidate["pricelabs"]["override_price_type"] == "fixed"
                for candidate in approval["candidates"]
            )
        )

    def test_fixed_final_with_matching_minmax_is_still_held_for_separate_handling(self):
        stay_date = "2026-09-16"
        review = build_six_month_review(
            listing_id=LISTING_ID,
            pricelabs_state={
                "listing_id": LISTING_ID,
                "items": [{"stay_date": stay_date, "currency": "EUR", "price": "120"}],
                "snapshot": {
                    "overrides": {
                        "overrides": [
                            {
                                "date": stay_date,
                                "currency": "EUR",
                                "price": "120",
                                "price_type": "fixed",
                                "min_price": "100",
                                "max_price": "160",
                            }
                        ]
                    }
                },
            },
            nowistay_state={"listing_id": LISTING_ID, "items": [{"stay_date": stay_date, "available": True}]},
            local_ranges=[
                LocalRangeState(
                    listing_id=LISTING_ID,
                    stay_date=stay_date_from_text(stay_date),
                    currency="EUR",
                    local_min=Decimal("100"),
                    target=Decimal("120"),
                    local_max=Decimal("160"),
                    evidence_ref="fixture",
                    source="fixture",
                )
            ],
            start_date=stay_date,
            end_date=stay_date,
            generated_at="2026-09-15T00:00:00Z",
        )

        item = review.items[0]
        self.assertEqual(item.action, ACTION_FIXED_FINAL_HOLD)
        self.assertIsNone(item.write_shape)
        self.assertEqual(item.reason, "existing-fixed-final-minmax-range-matches-local-range")
        self.assertIn("existing-fixed-final-price-without-current-airbnb-tip", item.flags)
        self.assertEqual(review.approval_package()["summary"]["total_candidates"], 0)

    def test_approval_package_blocks_bad_minmax_candidate_with_fixed_final_details(self):
        fixed = SixMonthReviewItem(
            listing_id=LISTING_ID,
            stay_date=stay_date_from_text("2026-09-16"),
            action=ACTION_MINMAX_ONLY_CANDIDATE,
            write_shape=WRITE_SHAPE_MINMAX_ONLY,
            flags=["existing-fixed-final-price-without-current-airbnb-tip"],
            reason="bad legacy candidate",
            pricelabs=PriceLabsDateState(
                stay_date=stay_date_from_text("2026-09-16"),
                currency="EUR",
                effective_price=Decimal("108"),
                override_price=Decimal("108"),
                override_price_type="fixed",
                reason="Ratelette approved minmax correction 012345abcdef - local range 100/120/165",
            ),
            nowistay=NowistayDateState(stay_date=stay_date_from_text("2026-09-16"), available=True),
            local_range=LocalRangeState(
                listing_id=LISTING_ID,
                stay_date=stay_date_from_text("2026-09-16"),
                currency="EUR",
                local_min=Decimal("100"),
                target=Decimal("120"),
                local_max=Decimal("165"),
                evidence_ref="fixture",
                source="fixture",
            ),
            airbnb_tip=None,
            proposed_min_price=Decimal("100"),
            proposed_max_price=Decimal("165"),
        )
        clean = SixMonthReviewItem(
            listing_id=LISTING_ID,
            stay_date=stay_date_from_text("2026-11-27"),
            action=ACTION_MINMAX_ONLY_CANDIDATE,
            write_shape=WRITE_SHAPE_MINMAX_ONLY,
            flags=[],
            reason="clean",
            pricelabs=PriceLabsDateState(
                stay_date=stay_date_from_text("2026-11-27"),
                currency="EUR",
                effective_price=Decimal("120"),
                override_min_price=Decimal("90"),
                override_max_price=Decimal("150"),
            ),
            nowistay=NowistayDateState(stay_date=stay_date_from_text("2026-11-27"), available=True),
            local_range=None,
            airbnb_tip=None,
            proposed_min_price=Decimal("100"),
            proposed_max_price=Decimal("160"),
        )
        review = SixMonthReview(
            listing_id=LISTING_ID,
            property_id="demo-property",
            generated_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
            start_date=stay_date_from_text("2026-09-16"),
            end_date=stay_date_from_text("2026-11-27"),
            items=[fixed, clean],
        )

        with self.assertRaisesRegex(
            ApprovalPackageValidationError,
            "total_candidates=2; minmax_candidates_total=2; fixed_final_in_minmax=1; clean_minmax_candidates=1",
        ) as context:
            review.approval_package()
        message = str(context.exception)
        self.assertIn("2026-09-16", message)
        self.assertIn("non_airbnb_tip_provenance_fixed_final_dates=['2026-09-16']", message)

    def test_write_package_preserves_existing_artifacts_when_validation_fails(self):
        with self.tmpdir() as tmp:
            review = build_six_month_review(
                listing_id=LISTING_ID,
                property_id="demo-property",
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


def month_days(count, *, start_month):
    month_lengths = {7: 31, 8: 31, 9: 30, 10: 31, 11: 30}
    emitted = 0
    for month in range(start_month, 12):
        for day in range(1, month_lengths[month] + 1):
            if emitted == count:
                return
            emitted += 1
            yield month, day


def stay_date_from_text(text):
    from datetime import date

    year, month, day = (int(part) for part in text.split("-"))
    return date(year, month, day)


if __name__ == "__main__":
    unittest.main()

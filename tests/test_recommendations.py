import json
import unittest

from ratelette.airbnb_reconciliation import reconcile_airbnb_tips
from ratelette.comparison import CurrentPrice, compare_prices
from ratelette.evidence.airbnb import parse_price_tip_csv
from ratelette.plans import build_plan_envelope, render_plan_text
from ratelette.recommendations import (
    REASON_AIRBNB_TIP_OBJECTIVE,
    REASON_CURRENT_ABOVE_LOCAL_MAX,
    REASON_CURRENT_BELOW_LOCAL_MIN,
    build_price_recommendations,
    recommendations_to_proposed_targets,
    render_recommendations_json,
)
from ratelette.ranges import PriceRange


class RecommendationTests(unittest.TestCase):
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

    def make_current(self, **overrides):
        data = {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "currency": "EUR",
            "price": "240",
            "source": "current-export",
            "evidence_ref": "export:1",
            "observed_at": "2026-06-20T10:00:00Z",
        }
        data.update(overrides)
        return CurrentPrice(**data)

    def test_below_floor_recommends_local_min(self):
        comparison = compare_prices([self.make_current(price="170")], [self.make_range()])

        recommendations = build_price_recommendations(comparison)

        self.assertEqual(recommendations[0].reason, REASON_CURRENT_BELOW_LOCAL_MIN)
        self.assertEqual(str(recommendations[0].target_price), "180")

    def test_above_max_recommends_local_max(self):
        comparison = compare_prices([self.make_current(price="350")], [self.make_range()])

        recommendations = build_price_recommendations(comparison)

        self.assertEqual(recommendations[0].reason, REASON_CURRENT_ABOVE_LOCAL_MAX)
        self.assertEqual(str(recommendations[0].target_price), "320")

    def test_airbnb_tip_becomes_recommendation_objective(self):
        price_range = self.make_range()
        comparison = compare_prices([self.make_current(price="240")], [price_range])
        airbnb = reconcile_airbnb_tips(
            parse_price_tip_csv("date,price_tip,currency,screenshot_ref\n2026-12-24,255,EUR,shot:1\n"),
            [price_range],
            listing_id="demo-listing",
        )

        recommendations = build_price_recommendations(comparison, airbnb)

        self.assertEqual(recommendations[0].reason, REASON_AIRBNB_TIP_OBJECTIVE)
        self.assertEqual(str(recommendations[0].target_price), "255")
        self.assertEqual(recommendations[0].evidence_ref, "shot:1")

    def test_below_floor_airbnb_tip_overrides_local_floor_recommendation(self):
        price_range = self.make_range()
        comparison = compare_prices([self.make_current(price="240")], [price_range])
        airbnb = reconcile_airbnb_tips(
            parse_price_tip_csv("date,price_tip,currency\n2026-12-24,170,EUR\n"),
            [price_range],
            listing_id="demo-listing",
        )

        recommendations = build_price_recommendations(comparison, airbnb)

        self.assertEqual(len(recommendations), 1)
        self.assertEqual(recommendations[0].reason, REASON_AIRBNB_TIP_OBJECTIVE)
        self.assertEqual(str(recommendations[0].target_price), "170")

    def test_above_max_airbnb_tip_overrides_local_max_recommendation(self):
        price_range = self.make_range()
        comparison = compare_prices([self.make_current(price="240")], [price_range])
        airbnb = reconcile_airbnb_tips(
            parse_price_tip_csv("date,price_tip,currency\n2026-12-24,350,EUR\n"),
            [price_range],
            listing_id="demo-listing",
        )

        recommendations = build_price_recommendations(comparison, airbnb)

        self.assertEqual(len(recommendations), 1)
        self.assertEqual(recommendations[0].reason, REASON_AIRBNB_TIP_OBJECTIVE)
        self.assertEqual(str(recommendations[0].target_price), "350")

    def tip_plan(self, rows, *, current="240", currency="EUR"):
        price_range = self.make_range()
        comparison = compare_prices([self.make_current(price=current, currency=currency)], [price_range])
        tips = parse_price_tip_csv(
            "date,price_tip,currency,captured_at,screenshot_ref\n"
            + "".join(f"2026-12-24,{row}\n" for row in rows)
        )
        airbnb = reconcile_airbnb_tips(tips, [price_range], listing_id="demo-listing")
        recommendations = build_price_recommendations(comparison, airbnb)
        plan = build_plan_envelope(
            comparison, recommendations_to_proposed_targets(recommendations),
            trusted_current_state=True, created_at="2026-06-22T12:00:00Z",
        )
        return recommendations, plan

    def test_only_same_currency_above_max_tip_reaches_the_plan(self):
        recommendations, plan = self.tip_plan(["350,USD,2026-06-22T11:00:00Z,foreign"])
        self.assertEqual(recommendations, [])
        self.assertEqual(plan.changes, [])

        recommendations, plan = self.tip_plan(["350,EUR,2026-06-22T11:00:00Z,local"])
        recommendation, = recommendations
        self.assertEqual(recommendation.reason, REASON_AIRBNB_TIP_OBJECTIVE)
        change, = plan.changes
        self.assertEqual((str(change.before_price), str(change.after_price), change.currency),
                         ("240", "350", "EUR"))
        self.assertIn("large-delta", change.risk_flags)

    def test_foreign_current_price_cannot_inherit_tip_or_local_floor(self):
        for rows in ([], ["350,EUR,2026-06-22T11:00:00Z,local"]):
            for current in ("240", "170"):
                with self.subTest(current=current, rows=rows):
                    recommendations, plan = self.tip_plan(rows, current=current, currency="USD")
                    self.assertEqual(recommendations, [])
                    self.assertEqual(plan.changes, [])

    def test_latest_capture_wins_before_filtering_in_either_input_order(self):
        # The older timestamp sorts last as text, but represents 10:00 UTC.
        old = "350,EUR,2026-06-22T13:00:00+03:00,old"
        new = "255,EUR,2026-06-22T11:00:00Z,new"
        for rows in ((old, new), (new, old)):
            with self.subTest(rows=rows):
                recommendations, plan = self.tip_plan(rows)
                recommendation, = recommendations
                self.assertEqual(str(recommendation.target_price), "255")
                self.assertEqual(recommendation.evidence_ref, "new")
                change, = plan.changes
                self.assertEqual((str(change.after_price), change.evidence_ref), ("255", "new"))
                recommendations, plan = self.tip_plan(rows, current="255")
                self.assertEqual(recommendations, [])
                self.assertEqual(plan.changes, [])

    def test_incompatible_or_conflicting_latest_tip_never_revives_an_older_target(self):
        old = "350,EUR,2026-06-22T10:00:00Z,old"
        for other in (
            "255,USD,2026-06-22T11:00:00Z,new",
            "255,EUR,2026-06-22T12:00:00+02:00,tied-price",
            "350,USD,2026-06-22T12:00:00+02:00,tied-currency",
        ):
            for rows in ((old, other), (other, old)):
                with self.subTest(rows=rows):
                    recommendations, plan = self.tip_plan(rows)
                    self.assertEqual(recommendations, [])
                    self.assertEqual(plan.changes, [])

    def test_recommendations_feed_plan_envelope(self):
        comparison = compare_prices([self.make_current(price="170")], [self.make_range()])
        recommendations = build_price_recommendations(comparison)

        plan = build_plan_envelope(
            comparison,
            recommendations_to_proposed_targets(recommendations),
            trusted_current_state=True,
            created_at="2026-06-22T00:00:00Z",
        )

        self.assertEqual(plan.changes[0].reason, REASON_CURRENT_BELOW_LOCAL_MIN)
        self.assertIn("Ratelette review-only plan", render_plan_text(plan))

    def test_recommendations_json_is_versioned(self):
        comparison = compare_prices([self.make_current(price="170")], [self.make_range()])

        payload = json.loads(render_recommendations_json(build_price_recommendations(comparison)))

        self.assertEqual(payload["schema_version"], "ratelette.price_recommendations/v1")
        self.assertEqual(payload["summary"]["total"], 1)


if __name__ == "__main__":
    unittest.main()

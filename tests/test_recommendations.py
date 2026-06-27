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

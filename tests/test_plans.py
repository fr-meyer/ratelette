import json
import unittest

from ratelette.comparison import CurrentPrice, compare_prices
from ratelette.plans import (
    RISK_LARGE_DELTA,
    PlanRefusal,
    build_plan_envelope,
    record_human_approval,
    render_plan_json,
)
from ratelette.ranges import PriceRange


class PlanEnvelopeTests(unittest.TestCase):
    def make_range(self, **overrides):
        data = {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "currency": "EUR",
            "local_min": "180",
            "target": "240",
            "local_max": "400",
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

    def make_comparison(self, current=None, price_range=None, **kwargs):
        return compare_prices(
            [current or self.make_current()],
            [price_range or self.make_range()],
            **kwargs,
        )

    def test_build_plan_envelope(self):
        plan = build_plan_envelope(
            self.make_comparison(),
            [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "target_price": "260",
                    "reason": "within local range",
                    "evidence_ref": "airbnb:tip-1",
                }
            ],
            trusted_current_state=True,
            created_at="2026-06-22T00:00:00Z",
        )

        payload = plan.as_dict()
        self.assertEqual(payload["schema_version"], "ratelette.plan_envelope/v1")
        self.assertEqual(payload["mode"], "review-only")
        self.assertFalse(payload["writes_enabled"])
        self.assertTrue(payload["requires_human_approval"])
        self.assertEqual(payload["changes"][0]["before_price"], "240")
        self.assertEqual(payload["changes"][0]["after_price"], "260")

    def test_refuses_untrusted_current_state(self):
        with self.assertRaises(PlanRefusal) as raised:
            build_plan_envelope(
                self.make_comparison(),
                [
                    {
                        "listing_id": "demo-listing",
                        "stay_date": "2026-12-24",
                        "target_price": "260",
                        "reason": "within local range",
                        "evidence_ref": "airbnb:tip-1",
                    }
                ],
                trusted_current_state=False,
            )

        self.assertIn("trusted current-state comparison is required", str(raised.exception))

    def test_refuses_stale_state(self):
        comparison = self.make_comparison(
            current=self.make_current(observed_at="2026-04-01T00:00:00Z"),
            reference_date="2026-06-22",
            max_evidence_age_days=30,
        )

        with self.assertRaises(PlanRefusal) as raised:
            build_plan_envelope(
                comparison,
                [
                    {
                        "listing_id": "demo-listing",
                        "stay_date": "2026-12-24",
                        "target_price": "260",
                        "reason": "within local range",
                        "evidence_ref": "airbnb:tip-1",
                    }
                ],
                trusted_current_state=True,
            )

        self.assertIn("stale current-state evidence", str(raised.exception))

    def test_large_delta_is_flagged(self):
        plan = build_plan_envelope(
            self.make_comparison(),
            [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "target_price": "310",
                    "reason": "large test move",
                    "evidence_ref": "manual:review",
                }
            ],
            trusted_current_state=True,
        )

        self.assertIn(RISK_LARGE_DELTA, plan.changes[0].risk_flags)

    def test_record_human_approval(self):
        plan = build_plan_envelope(
            self.make_comparison(),
            [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "target_price": "260",
                    "reason": "within local range",
                    "evidence_ref": "airbnb:tip-1",
                }
            ],
            trusted_current_state=True,
        )

        approved = record_human_approval(
            plan,
            approver="reviewer",
            decision="approved",
            approved_at="2026-06-22T01:00:00Z",
            note="synthetic approval record",
        )

        self.assertEqual(approved.approvals[0].approver, "reviewer")
        self.assertEqual(approved.approvals[0].decision, "approved")

    def test_render_plan_json(self):
        plan = build_plan_envelope(
            self.make_comparison(),
            [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "target_price": "260",
                    "reason": "within local range",
                    "evidence_ref": "airbnb:tip-1",
                }
            ],
            trusted_current_state=True,
        )

        payload = json.loads(render_plan_json(plan))

        self.assertEqual(payload["schema_version"], "ratelette.plan_envelope/v1")
        self.assertEqual(payload["approvals"], [])


if __name__ == "__main__":
    unittest.main()

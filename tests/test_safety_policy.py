import json
import unittest

from ratelette.comparison import CurrentPrice, compare_prices
from ratelette.plans import build_plan_envelope, render_plan_json
from ratelette.ranges import PriceRange
from ratelette.safety_policy import (
    APPROVAL_STATUS_BLOCKED,
    APPROVAL_STATUS_REVIEWABLE,
    CODE_DELTA_ABSOLUTE,
    CODE_DELTA_PERCENT,
    CODE_MISSING_PREVIOUS_STATE,
    CODE_NEAR_TERM_DELTA_PERCENT,
    PlanSafetyPolicy,
    evaluate_plan_safety,
    mark_plan_safety,
    render_plan_safety_json,
    render_plan_safety_text,
)
from ratelette.storage import make_price_history_record


class PlanSafetyPolicyTests(unittest.TestCase):
    def make_range(self, **overrides):
        data = {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "currency": "EUR",
            "local_min": "180",
            "target": "240",
            "local_max": "500",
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

    def make_plan(self, *, stay_date="2026-12-24", before_price="240", after_price="250"):
        current = self.make_current(stay_date=stay_date, price=before_price)
        price_range = self.make_range(stay_date=stay_date)
        comparison = compare_prices([current], [price_range])
        return build_plan_envelope(
            comparison,
            [
                {
                    "listing_id": "demo-listing",
                    "stay_date": stay_date,
                    "target_price": after_price,
                    "reason": "policy test",
                    "evidence_ref": "test:policy",
                }
            ],
            trusted_current_state=True,
            created_at="2026-06-22T12:00:00Z",
        )

    def make_history(self, *, stay_date="2026-12-24", price="240", observed_at="2026-06-22T10:00:00Z"):
        return make_price_history_record(
            history_id=f"history-{stay_date}",
            listing_id="demo-listing",
            stay_date=stay_date,
            currency="EUR",
            price=price,
            source="fixture",
            observed_at=observed_at,
            created_at="2026-06-22T10:01:00Z",
        )

    def test_reviewable_when_previous_state_and_deltas_are_within_policy(self):
        plan = self.make_plan(after_price="250")
        report = evaluate_plan_safety(
            plan,
            previous_prices=[self.make_history(price="240")],
            reference_date="2026-06-22",
        )
        marked = mark_plan_safety(plan, report)

        self.assertEqual(report.status, APPROVAL_STATUS_REVIEWABLE)
        self.assertFalse(report.approval_blocked)
        self.assertEqual(report.issues, [])
        self.assertEqual(marked.as_dict()["approval_status"], APPROVAL_STATUS_REVIEWABLE)
        self.assertEqual(marked.as_dict()["approval_blockers"], [])

    def test_missing_previous_state_blocks_approval(self):
        plan = self.make_plan(after_price="250")

        report = evaluate_plan_safety(plan, reference_date="2026-06-22")
        marked = mark_plan_safety(plan, report)

        self.assertEqual(report.status, APPROVAL_STATUS_BLOCKED)
        self.assertIn(CODE_MISSING_PREVIOUS_STATE, report.blocking_codes)
        self.assertEqual(marked.as_dict()["approval_status"], APPROVAL_STATUS_BLOCKED)
        self.assertIn(CODE_MISSING_PREVIOUS_STATE, marked.as_dict()["approval_blockers"])

    def test_large_absolute_and_percent_delta_blocks_approval(self):
        plan = self.make_plan(before_price="200", after_price="320")

        report = evaluate_plan_safety(
            plan,
            previous_prices=[self.make_history(price="200")],
            reference_date="2026-06-22",
        )

        self.assertEqual(report.status, APPROVAL_STATUS_BLOCKED)
        self.assertIn(CODE_DELTA_ABSOLUTE, report.blocking_codes)
        self.assertIn(CODE_DELTA_PERCENT, report.blocking_codes)

    def test_near_term_uses_stricter_percent_threshold(self):
        plan = self.make_plan(stay_date="2026-06-30", before_price="240", after_price="270")

        report = evaluate_plan_safety(
            plan,
            previous_prices=[self.make_history(stay_date="2026-06-30", price="240")],
            reference_date="2026-06-22",
        )

        self.assertEqual(report.status, APPROVAL_STATUS_BLOCKED)
        self.assertIn(CODE_NEAR_TERM_DELTA_PERCENT, report.blocking_codes)
        self.assertNotIn(CODE_DELTA_PERCENT, report.blocking_codes)

    def test_policy_validation_rejects_negative_thresholds(self):
        with self.assertRaises(ValueError):
            PlanSafetyPolicy(max_delta_percent="-0.01")

    def test_plan_json_marks_default_approval_status(self):
        plan = self.make_plan()
        payload = json.loads(render_plan_json(plan))

        self.assertEqual(payload["approval_status"], APPROVAL_STATUS_REVIEWABLE)
        self.assertEqual(payload["approval_blockers"], [])

    def test_render_safety_report(self):
        plan = self.make_plan()
        report = evaluate_plan_safety(plan, previous_prices=[self.make_history()])

        payload = json.loads(render_plan_safety_json(report))
        text = render_plan_safety_text(report)

        self.assertEqual(payload["schema_version"], "ratelette.plan_safety_report/v1")
        self.assertIn("Ratelette plan safety report", text)


if __name__ == "__main__":
    unittest.main()

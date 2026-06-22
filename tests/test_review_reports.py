import json
import unittest
from datetime import date
from decimal import Decimal

from ratelette.plans import PlanChange, PlanEnvelope, RISK_LARGE_DELTA
from ratelette.recommendations import (
    REASON_AIRBNB_TIP_COMPATIBLE,
    REASON_CURRENT_BELOW_LOCAL_MIN,
)
from ratelette.review_reports import (
    BUCKET_AIRBNB_TIP_LARGE_DELTA,
    BUCKET_BELOW_FLOOR,
    BUCKET_CHRISTMAS_MARKET,
    BUCKET_LARGE_DELTA,
    BUCKET_NEAR_TERM,
    BUCKET_WEAK_WEEKDAY,
    TAG_CHRISTMAS_MARKET,
    TAG_EVENT_OR_HOLIDAY,
    TAG_WEAK_WEEKDAY,
    URGENCY_IMMEDIATE,
    build_plan_review_report,
    render_plan_review_json,
    render_plan_review_text,
)


class ReviewReportTests(unittest.TestCase):
    def make_plan(self):
        return PlanEnvelope(
            id="plan-1",
            created_at="2026-06-22T00:00:00Z",
            mode="review-only",
            writes_enabled=False,
            trusted_current_state=True,
            requires_human_approval=True,
            approvals=[],
            changes=[
                PlanChange(
                    listing_id="demo-listing",
                    stay_date=date(2026, 6, 24),
                    currency="EUR",
                    before_price=Decimal("100"),
                    after_price=Decimal("180"),
                    reason=REASON_CURRENT_BELOW_LOCAL_MIN,
                    evidence_ref="manual:weekday",
                    risk_flags=["below-floor", RISK_LARGE_DELTA],
                ),
                PlanChange(
                    listing_id="demo-listing",
                    stay_date=date(2026, 7, 12),
                    currency="EUR",
                    before_price=Decimal("150"),
                    after_price=Decimal("210"),
                    reason=REASON_AIRBNB_TIP_COMPATIBLE,
                    evidence_ref="festival:example-town",
                    risk_flags=[RISK_LARGE_DELTA],
                ),
                PlanChange(
                    listing_id="demo-listing",
                    stay_date=date(2026, 12, 5),
                    currency="EUR",
                    before_price=Decimal("180"),
                    after_price=Decimal("260"),
                    reason=REASON_CURRENT_BELOW_LOCAL_MIN,
                    evidence_ref="manual:christmas",
                    risk_flags=[RISK_LARGE_DELTA],
                ),
            ],
        )

    def test_review_report_groups_counts(self):
        report = build_plan_review_report(self.make_plan(), reference_date="2026-06-22")

        self.assertEqual(report.counts["urgency"][URGENCY_IMMEDIATE], 1)
        self.assertEqual(report.counts["month"]["2026-12"], 1)
        self.assertEqual(report.counts["reason"][REASON_CURRENT_BELOW_LOCAL_MIN], 2)
        self.assertEqual(report.counts["risk_flag"][RISK_LARGE_DELTA], 3)

    def test_review_report_tags_context(self):
        report = build_plan_review_report(self.make_plan(), reference_date="2026-06-22")
        items = {item.change.stay_date.isoformat(): item for item in report.top_actions}

        self.assertIn(TAG_WEAK_WEEKDAY, items["2026-06-24"].tags)
        self.assertIn(TAG_EVENT_OR_HOLIDAY, items["2026-07-12"].tags)
        self.assertIn(TAG_CHRISTMAS_MARKET, items["2026-12-05"].tags)

    def test_top_actions_prioritize_immediate_large_delta(self):
        report = build_plan_review_report(self.make_plan(), reference_date="2026-06-22", top_limit=1)

        self.assertEqual(len(report.top_actions), 1)
        self.assertEqual(report.top_actions[0].change.stay_date.isoformat(), "2026-06-24")
        self.assertIn(RISK_LARGE_DELTA, report.top_actions[0].review_reasons)

    def test_action_buckets_group_operational_review_cases(self):
        report = build_plan_review_report(
            self.make_plan(),
            reference_date="2026-06-22",
            bucket_limit=1,
        )

        self.assertEqual(len(report.action_buckets[BUCKET_NEAR_TERM]), 1)
        self.assertEqual(len(report.action_buckets[BUCKET_LARGE_DELTA]), 1)
        self.assertEqual(len(report.action_buckets[BUCKET_CHRISTMAS_MARKET]), 1)
        self.assertEqual(len(report.action_buckets[BUCKET_WEAK_WEEKDAY]), 1)
        self.assertEqual(len(report.action_buckets[BUCKET_BELOW_FLOOR]), 1)
        self.assertEqual(len(report.action_buckets[BUCKET_AIRBNB_TIP_LARGE_DELTA]), 1)

    def test_json_and_text_renderers(self):
        report = build_plan_review_report(self.make_plan(), reference_date="2026-06-22")

        payload = json.loads(render_plan_review_json(report))
        text = render_plan_review_text(report)

        self.assertEqual(payload["schema_version"], "ratelette.plan_review_report/v1")
        self.assertIn("action_buckets", payload["summary"])
        self.assertIn("action_buckets", payload)
        self.assertIn(BUCKET_LARGE_DELTA, payload["action_buckets"])
        self.assertIn("Action buckets", text)
        self.assertIn("Top actions", text)
        self.assertIn("Needs human review", text)

    def test_bucket_limit_must_be_non_negative(self):
        with self.assertRaises(ValueError):
            build_plan_review_report(
                self.make_plan(),
                reference_date="2026-06-22",
                bucket_limit=-1,
            )


if __name__ == "__main__":
    unittest.main()

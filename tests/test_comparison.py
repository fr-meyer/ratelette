import json
import unittest

from ratelette.comparison import (
    FLAG_ABOVE_MAX,
    FLAG_BELOW_FLOOR,
    FLAG_MISSING_RANGE,
    FLAG_STALE_EVIDENCE,
    CurrentPrice,
    compare_prices,
    current_price_from_mapping,
    import_current_prices_csv,
    import_current_prices_json,
    render_price_comparison_json,
    render_price_comparison_text,
)
from ratelette.ranges import PriceRange


class PriceComparisonTests(unittest.TestCase):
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
            "source": "pricelabs-export",
            "evidence_ref": "export:1",
            "observed_at": "2026-06-20T10:00:00Z",
        }
        data.update(overrides)
        return CurrentPrice(**data)

    def test_current_price_mapping_accepts_current_price_alias(self):
        current = current_price_from_mapping(
            {
                "listing_id": "demo-listing",
                "date": "2026-12-24",
                "currency": "eur",
                "current_price": "240",
                "source": "fixture",
                "evidence_ref": "fixture:1",
                "observed_at": "2026-06-20T10:00:00Z",
            }
        )

        self.assertEqual(current.currency, "EUR")
        self.assertEqual(current.stay_date.isoformat(), "2026-12-24")

    def test_import_current_prices_csv_reports_rows(self):
        result = import_current_prices_csv(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,EUR,240,fixture,fixture:1,2026-06-20T10:00:00Z\n"
        )

        self.assertTrue(result.ok)
        self.assertEqual(len(result.current_prices), 1)

    def test_import_current_prices_json_accepts_snapshot_shape(self):
        result = import_current_prices_json(
            json.dumps(
                {
                    "current_prices": [
                        {
                            "listing_id": "demo-listing",
                            "date": "2026-12-24",
                            "currency": "EUR",
                            "current_price": "240",
                            "source": "fixture",
                            "evidence_ref": "fixture:1",
                            "observed_at": "2026-06-20T10:00:00Z",
                        }
                    ]
                }
            )
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.current_prices[0].source, "fixture")

    def test_compare_marks_ok_price(self):
        report = compare_prices([self.make_current()], [self.make_range()])

        self.assertEqual(report.items[0].flags, [])
        self.assertEqual(report.as_dict()["summary"]["counts"]["ok"], 1)

    def test_compare_flags_below_floor(self):
        report = compare_prices([self.make_current(price="170")], [self.make_range()])

        self.assertIn(FLAG_BELOW_FLOOR, report.items[0].flags)

    def test_compare_flags_above_max(self):
        report = compare_prices([self.make_current(price="350")], [self.make_range()])

        self.assertIn(FLAG_ABOVE_MAX, report.items[0].flags)

    def test_compare_flags_missing_range(self):
        report = compare_prices([self.make_current(stay_date="2026-12-25")], [self.make_range()])

        self.assertIn(FLAG_MISSING_RANGE, report.items[0].flags)

    def test_compare_flags_stale_evidence(self):
        report = compare_prices(
            [self.make_current(observed_at="2026-04-01T00:00:00Z")],
            [self.make_range()],
            reference_date="2026-06-22",
            max_evidence_age_days=30,
        )

        self.assertIn(FLAG_STALE_EVIDENCE, report.items[0].flags)

    def test_compare_flags_stale_range_evidence(self):
        report = compare_prices(
            [self.make_current()],
            [self.make_range(evidence_observed_at="2026-04-01T00:00:00Z")],
            reference_date="2026-06-22",
            max_evidence_age_days=30,
        )

        self.assertIn(FLAG_STALE_EVIDENCE, report.items[0].flags)

    def test_render_text_report(self):
        report = compare_prices([self.make_current(price="350")], [self.make_range()])

        text = render_price_comparison_text(report)

        self.assertIn("Ratelette price comparison", text)
        self.assertIn("above-max", text)

    def test_render_json_report(self):
        report = compare_prices([self.make_current(price="350")], [self.make_range()])

        payload = json.loads(render_price_comparison_json(report))

        self.assertEqual(payload["schema_version"], "ratelette.price_comparison/v1")
        self.assertEqual(payload["summary"]["counts"][FLAG_ABOVE_MAX], 1)


if __name__ == "__main__":
    unittest.main()

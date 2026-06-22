import json
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from ratelette.ranges import (
    PriceRange,
    PriceRangeError,
    PriceRangeValidationError,
    price_range_from_mapping,
    validate_price_ranges,
)


class PriceRangeTests(unittest.TestCase):
    def make_range(self, **overrides):
        data = {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "currency": "eur",
            "local_min": "180",
            "target": "240",
            "local_max": "320",
            "source": "manual-floor-review",
            "evidence_ref": "worksheet:demo-row-1",
            "evidence_observed_at": "2026-06-20T09:00:00Z",
        }
        data.update(overrides)
        return PriceRange(**data)

    def test_valid_range_normalizes_values(self):
        price_range = self.make_range()

        self.assertEqual(price_range.currency, "EUR")
        self.assertEqual(price_range.local_min, Decimal("180"))
        self.assertEqual(price_range.target, Decimal("240"))
        self.assertEqual(price_range.local_max, Decimal("320"))
        self.assertEqual(price_range.valid_from.isoformat(), "2026-12-24")
        self.assertEqual(price_range.valid_to.isoformat(), "2026-12-24")

    def test_serializes_without_private_source_data(self):
        data = self.make_range().as_dict()

        self.assertEqual(data["listing_id"], "demo-listing")
        self.assertEqual(data["stay_date"], "2026-12-24")
        self.assertEqual(data["local_min"], "180")
        self.assertEqual(data["evidence_ref"], "worksheet:demo-row-1")

    def test_mapping_accepts_date_alias(self):
        price_range = price_range_from_mapping(
            {
                "listing_id": "demo-listing",
                "date": "2026-12-24",
                "currency": "EUR",
                "local_min": "180",
                "target": "240",
                "local_max": "320",
                "source": "manual",
                "evidence_ref": "review:1",
                "observed_at": "2026-06-20T09:00:00+00:00",
            }
        )

        self.assertEqual(price_range.stay_date.isoformat(), "2026-12-24")
        self.assertEqual(price_range.evidence_observed_at.tzinfo, timezone.utc)

    def test_validate_rejects_unordered_ranges(self):
        with self.assertRaises(PriceRangeValidationError) as raised:
            validate_price_ranges([self.make_range(local_min="250", target="240")])

        self.assertIn("local_min must be less than or equal to target", str(raised.exception))

    def test_validate_rejects_missing_evidence(self):
        with self.assertRaises(PriceRangeValidationError) as raised:
            validate_price_ranges([self.make_range(evidence_ref="")])

        self.assertIn("evidence_ref is required", str(raised.exception))

    def test_validate_rejects_stale_evidence(self):
        with self.assertRaises(PriceRangeValidationError) as raised:
            validate_price_ranges(
                [self.make_range(evidence_observed_at="2026-04-01T00:00:00Z")],
                reference_date="2026-06-22",
                max_evidence_age_days=30,
            )

        self.assertIn("evidence_observed_at is stale", str(raised.exception))

    def test_validate_rejects_overlapping_ranges_for_same_source(self):
        first = self.make_range(valid_from="2026-06-01", valid_to="2026-06-30")
        second = self.make_range(valid_from="2026-06-15", valid_to="2026-07-15")

        with self.assertRaises(PriceRangeValidationError) as raised:
            validate_price_ranges([first, second])

        self.assertIn("overlapping ranges", str(raised.exception))

    def test_validate_allows_same_date_from_different_sources(self):
        ranges = validate_price_ranges(
            [
                self.make_range(source="manual-floor-review"),
                self.make_range(source="airbnb-tip-review", evidence_ref="airbnb:tip-1"),
            ],
            reference_date=datetime(2026, 6, 22, tzinfo=timezone.utc),
            max_evidence_age_days=30,
        )

        self.assertEqual(len(ranges), 2)

    def test_invalid_money_fails_closed(self):
        with self.assertRaises(PriceRangeError):
            self.make_range(local_min="not-a-number")

    def test_schema_file_is_valid_json(self):
        schema_path = Path(__file__).resolve().parents[1] / "schemas" / "price-range-v1.schema.json"

        schema = json.loads(schema_path.read_text())

        self.assertIn("local_min", schema["required"])
        self.assertIn("target", schema["required"])
        self.assertIn("local_max", schema["required"])


if __name__ == "__main__":
    unittest.main()

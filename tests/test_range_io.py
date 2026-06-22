import json
import unittest

from ratelette.range_io import (
    build_price_range_snapshot,
    export_price_ranges_csv,
    export_price_ranges_json,
    import_price_ranges_csv,
    import_price_ranges_json,
    import_result_to_dict,
)


CSV_TEXT = (
    "listing_id,stay_date,currency,local_min,target,local_max,source,evidence_ref,evidence_observed_at,valid_from,valid_to,note\n"
    "demo-listing,2026-12-24,eur,180,240,320,manual,review:1,2026-06-20T09:00:00Z,,,holiday\n"
)


class RangeIoTests(unittest.TestCase):
    def test_import_price_ranges_csv(self):
        result = import_price_ranges_csv(CSV_TEXT, reference_date="2026-06-22", max_evidence_age_days=30)

        self.assertTrue(result.ok)
        self.assertEqual(len(result.ranges), 1)
        self.assertEqual(result.ranges[0].currency, "EUR")
        self.assertEqual(result.ranges[0].note, "holiday")

    def test_import_price_ranges_csv_reports_row_errors(self):
        text = CSV_TEXT.replace(",180,240,320,", ",not-a-number,240,320,")

        result = import_price_ranges_csv(text)

        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 2)
        self.assertIn("local_min must be numeric", result.errors[0].message)

    def test_import_price_ranges_json_accepts_snapshot_shape(self):
        payload = {
            "schema_version": "ratelette.price_ranges/v1",
            "ranges": [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "currency": "EUR",
                    "local_min": "180",
                    "target": "240",
                    "local_max": "320",
                    "source": "manual",
                    "evidence_ref": "review:1",
                    "evidence_observed_at": "2026-06-20T09:00:00+00:00",
                }
            ],
        }

        result = import_price_ranges_json(json.dumps(payload))

        self.assertTrue(result.ok)
        self.assertEqual(result.ranges[0].listing_id, "demo-listing")

    def test_import_price_ranges_json_reports_invalid_payload(self):
        result = import_price_ranges_json('{"not_ranges": []}')

        self.assertFalse(result.ok)
        self.assertIn("must be a list or contain ranges", result.errors[0].message)

    def test_export_price_ranges_csv(self):
        result = import_price_ranges_csv(CSV_TEXT)

        exported = export_price_ranges_csv(result.ranges)

        self.assertIn("listing_id,stay_date,currency,local_min,target,local_max", exported)
        self.assertIn("demo-listing,2026-12-24,EUR,180,240,320", exported)

    def test_export_price_ranges_json(self):
        result = import_price_ranges_csv(CSV_TEXT)

        exported = json.loads(export_price_ranges_json(result.ranges))

        self.assertEqual(exported["schema_version"], "ratelette.price_ranges/v1")
        self.assertEqual(exported["ranges"][0]["target"], "240")

    def test_build_price_range_snapshot(self):
        result = import_price_ranges_csv(CSV_TEXT)

        snapshot = build_price_range_snapshot(result.ranges)

        self.assertEqual(snapshot["schema_version"], "ratelette.price_ranges/v1")
        self.assertEqual(snapshot["ranges"][0]["source"], "manual")

    def test_validation_errors_are_reported(self):
        first = CSV_TEXT
        second = CSV_TEXT.replace("review:1", "review:2")
        text = first + second.split("\n", maxsplit=1)[1]

        result = import_price_ranges_csv(text)

        self.assertFalse(result.ok)
        self.assertIn("overlapping ranges", result.errors[0].message)

    def test_import_result_to_dict(self):
        result = import_price_ranges_csv(CSV_TEXT)

        payload = import_result_to_dict(result)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["ranges"][0]["listing_id"], "demo-listing")


if __name__ == "__main__":
    unittest.main()

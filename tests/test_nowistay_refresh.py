import json
import tempfile
import unittest
from pathlib import Path

from ratelette.nowistay_refresh import (
    NOWISTAY_CURRENT_STATE_SCHEMA,
    normalize_nowistay_current_state,
    normalize_nowistay_input_file,
    render_current_prices_csv,
)


NOWISTAY_INPUT = {
    "calendar_ari": {
        "days": [
            {
                "date": "2026-12-01",
                "rate": 180,
                "currency": "EUR",
                "min_stay": 2,
                "available": True,
            },
            {
                "date": "2026-12-02",
                "price": "190",
                "minimum_nights": "3",
                "status": "blocked",
            },
        ]
    }
}


class NowistayRefreshTests(unittest.TestCase):
    def test_normalizes_calendar_ari_to_state_and_current_prices(self):
        result = normalize_nowistay_current_state(
            NOWISTAY_INPUT,
            listing_id="demo-listing",
            property_id="demo-property",
            observed_at="2026-06-22T10:00:00Z",
            evidence_ref="private-nowistay.json",
        )

        self.assertTrue(result.ok)
        payload = result.as_dict()
        self.assertEqual(payload["schema_version"], NOWISTAY_CURRENT_STATE_SCHEMA)
        self.assertEqual(payload["summary"]["items"], 2)
        self.assertEqual(payload["summary"]["current_prices"], 2)
        self.assertEqual(payload["summary"]["date_window"]["start"], "2026-12-01")
        self.assertEqual(result.items[0].available, True)
        self.assertEqual(result.items[1].available, False)
        self.assertEqual(result.current_prices[0].price, 180)

    def test_availability_zero_stays_closed_when_stop_sell_is_false(self):
        result = normalize_nowistay_current_state(
            {"days": [
                {"date": "2026-12-01", "rate": 180, "availability": 0, "stop_sell": False},
                {"date": "2026-12-02", "rate": 190, "availability": 1, "stop_sell": False},
                {"date": "2026-12-03", "rate": 200, "availability": 1, "stop_sell": True},
            ]},
            listing_id="demo-listing",
            observed_at="2026-09-21T10:00:00Z",
        )

        self.assertTrue(result.ok)
        self.assertEqual([item.available for item in result.items], [False, True, False])

    def test_zero_inventory_is_not_reopened_by_false_camel_case_restrictions(self):
        result = normalize_nowistay_current_state(
            {"days": [{
                "date": "2026-12-01",
                "rate": 180,
                "availability": 0,
                "stopSell": False,
                "closedToArrival": False,
                "closedToDeparture": False,
                "restricted": False,
            }]},
            listing_id="demo-listing",
            observed_at="2026-09-21T10:00:00Z",
        )

        self.assertTrue(result.ok)
        self.assertIs(result.items[0].available, False)

    def test_normalizes_public_rest_camel_case_and_top_level_currency(self):
        result = normalize_nowistay_current_state(
            {
                "propertyId": 987654,
                "from": "2026-12-01",
                "to": "2026-12-01",
                "currency": "USD",
                "days": [
                    {
                        "date": "2026-12-01",
                        "rate": 180,
                        "availability": 1,
                        "minStay": 2,
                        "stopSell": False,
                        "closedToArrival": False,
                        "closedToDeparture": False,
                        "restricted": False,
                    }
                ],
            },
            listing_id="demo-listing",
            property_id="987654",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.items[0].price, "180")
        self.assertEqual(result.items[0].currency, "USD")
        self.assertEqual(result.items[0].min_stay, 2)
        self.assertTrue(result.items[0].available)

    def test_any_independent_public_rest_restriction_closes_the_date(self):
        restriction_keys = ("stopSell", "restricted", "closedToArrival", "closedToDeparture")
        rows = []
        for offset, restriction_key in enumerate(restriction_keys, start=1):
            row = {
                "date": f"2026-12-{offset:02d}",
                "availability": 1,
                "stopSell": False,
                "restricted": False,
                "closedToArrival": False,
                "closedToDeparture": False,
            }
            row[restriction_key] = True
            rows.append(row)

        result = normalize_nowistay_current_state(
            {"days": rows},
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertTrue(result.ok)
        self.assertEqual([item.available for item in result.items], [False] * 4)

    def test_transport_wrappers_are_not_accepted_as_calendar_data(self):
        result = normalize_nowistay_current_state(
            {"structuredContent": {"days": [{"date": "2026-12-01", "rate": 180}]}},
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertFalse(result.ok)
        self.assertIn("no Nowistay calendar rows", result.errors[0].message)

    def test_duplicate_dates_fail_closed(self):
        result = normalize_nowistay_current_state(
            {"days": [
                {"date": "2026-12-01", "rate": 180},
                {"date": "2026-12-01", "rate": 190},
            ]},
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertFalse(result.ok)
        self.assertEqual(len(result.items), 1)
        self.assertIn("duplicate", result.errors[0].message)

    def test_current_prices_render_as_evidence_csv(self):
        result = normalize_nowistay_current_state(
            NOWISTAY_INPUT,
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
        )

        text = render_current_prices_csv(result.current_prices)

        self.assertIn("listing_id,stay_date,currency,price,source,evidence_ref,observed_at", text)
        self.assertIn("demo-listing,2026-12-01,EUR,180", text)

    def test_input_file_loader_reports_bad_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nowistay.json"
            path.write_text(
                json.dumps({"days": [{"date": "not-a-date", "rate": 180}]}),
                encoding="utf-8",
            )

            result = normalize_nowistay_input_file(
                path,
                listing_id="demo-listing",
                observed_at="2026-06-22T10:00:00Z",
            )

        self.assertFalse(result.ok)
        self.assertEqual(result.as_dict()["summary"]["errors"], 1)

    def test_empty_payload_fails_closed(self):
        result = normalize_nowistay_current_state(
            {},
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].index, 0)
        self.assertIn("no Nowistay calendar rows", result.errors[0].message)


if __name__ == "__main__":
    unittest.main()

import unittest
from decimal import Decimal

from ratelette.evidence.airbnb import (
    AirbnbEvidenceError,
    build_airbnb_evidence_snapshot,
    parse_price_tip_csv,
    parse_price_tip_json,
)


class AirbnbEvidenceTests(unittest.TestCase):
    def test_parse_price_tip_csv(self):
        rows = parse_price_tip_csv(
            "date,price_tip,currency,captured_at,screenshot_ref,note\n"
            "2026-12-24,250,eur,2026-06-22T00:00:00Z,screenshots/demo.png,inside band\n"
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].date, "2026-12-24")
        self.assertEqual(rows[0].price_tip, Decimal("250"))
        self.assertEqual(rows[0].currency, "EUR")
        self.assertEqual(rows[0].screenshot_ref, "screenshots/demo.png")

    def test_blank_rows_are_ignored(self):
        rows = parse_price_tip_csv("date,price_tip,currency\n\n2026-12-24,,EUR\n")

        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0].price_tip)

    def test_missing_date_column_fails(self):
        with self.assertRaises(AirbnbEvidenceError):
            parse_price_tip_csv("price_tip,currency\n250,EUR\n")

    def test_invalid_price_tip_fails(self):
        with self.assertRaises(AirbnbEvidenceError):
            parse_price_tip_csv("date,price_tip,currency\n2026-12-24,not-a-number,EUR\n")

    def test_nonpositive_and_nonfinite_tips_cannot_become_price_objectives(self):
        for value in ("0", "-1", "NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value):
                with self.assertRaises(AirbnbEvidenceError):
                    parse_price_tip_csv(f"date,price_tip,currency\n2026-12-24,{value},EUR\n")
                with self.assertRaises(AirbnbEvidenceError):
                    parse_price_tip_json('[{"date":"2026-12-24","price_tip":"' + value + '","currency":"EUR"}]')

    def test_build_snapshot(self):
        rows = parse_price_tip_csv("date,price_tip,currency\n2026-12-24,250,EUR\n")

        snapshot = build_airbnb_evidence_snapshot(rows, listing_id="demo-listing")

        self.assertEqual(snapshot["source"], "airbnb")
        self.assertEqual(snapshot["schema_version"], "ratelette.airbnb.evidence/v1")
        self.assertEqual(snapshot["listing_id"], "demo-listing")
        self.assertEqual(snapshot["price_tips"][0]["price_tip"], "250")

    def test_parse_price_tip_json(self):
        rows = parse_price_tip_json(
            '{"price_tips":[{"date":"2026-12-24","price_tip":"250","currency":"EUR"}]}'
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].price_tip, Decimal("250"))


if __name__ == "__main__":
    unittest.main()

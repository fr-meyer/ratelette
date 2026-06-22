import json
import unittest

from ratelette.booking_history import BookingHistoryRecord
from ratelette.comparison import CurrentPrice
from ratelette.evidence.airbnb import AirbnbPriceTipEvidence
from ratelette.range_generation import (
    generate_ranges_from_evidence,
    render_generated_ranges_json,
    render_generated_ranges_text,
)


class RangeGenerationTests(unittest.TestCase):
    def test_generate_ranges_from_current_tip_and_booking_history(self):
        report = generate_ranges_from_evidence(
            listing_id="demo-listing",
            current_prices=[
                CurrentPrice(
                    listing_id="demo-listing",
                    stay_date="2026-12-24",
                    currency="EUR",
                    price="250",
                    source="nowistay",
                    evidence_ref="current:1",
                    observed_at="2026-06-22T10:00:00Z",
                )
            ],
            airbnb_tips=[
                AirbnbPriceTipEvidence(
                    date="2026-12-24",
                    price_tip="260",
                    currency="EUR",
                    captured_at="2026-06-22T11:00:00Z",
                    screenshot_ref="screenshots/demo.png",
                )
            ],
            booking_history=[
                BookingHistoryRecord(
                    listing_id="demo-listing",
                    stay_date="2026-12-24",
                    occupancy_status="booked",
                    currency="EUR",
                    adr="240",
                    source="fixture",
                    evidence_ref="history:1",
                    observed_at="2026-06-22T12:00:00Z",
                )
            ],
        )

        self.assertEqual(len(report.ranges), 1)
        generated = report.ranges[0]
        self.assertEqual(str(generated.local_min), "204.00")
        self.assertEqual(str(generated.target), "250.00")
        self.assertEqual(str(generated.local_max), "312.00")
        self.assertEqual(generated.evidence_observed_at.isoformat(), "2026-06-22T12:00:00+00:00")
        self.assertIn("history:1", generated.evidence_ref)

    def test_mixed_currency_bucket_warns_and_skips(self):
        report = generate_ranges_from_evidence(
            listing_id="demo-listing",
            current_prices=[
                CurrentPrice(
                    listing_id="demo-listing",
                    stay_date="2026-12-24",
                    currency="EUR",
                    price="250",
                    source="nowistay",
                    evidence_ref="current:1",
                    observed_at="2026-06-22T10:00:00Z",
                ),
                CurrentPrice(
                    listing_id="demo-listing",
                    stay_date="2026-12-24",
                    currency="USD",
                    price="300",
                    source="fixture",
                    evidence_ref="current:2",
                    observed_at="2026-06-22T10:00:00Z",
                ),
            ],
            airbnb_tips=[],
            booking_history=[],
        )

        self.assertEqual(report.ranges, [])
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("mixed currencies", report.warnings[0].message)

    def test_renderers_are_read_only(self):
        report = generate_ranges_from_evidence(
            listing_id="demo-listing",
            current_prices=[
                CurrentPrice(
                    listing_id="demo-listing",
                    stay_date="2026-12-24",
                    currency="EUR",
                    price="250",
                    source="nowistay",
                    evidence_ref="current:1",
                    observed_at="2026-06-22T10:00:00Z",
                )
            ],
            airbnb_tips=[],
            booking_history=[],
        )

        payload = json.loads(render_generated_ranges_json(report))
        text = render_generated_ranges_text(report)

        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["schema_version"], "ratelette.generated_ranges/v1")
        self.assertIn("Writes enabled: no", text)


if __name__ == "__main__":
    unittest.main()

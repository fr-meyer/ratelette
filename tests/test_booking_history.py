import json
import unittest

from ratelette.booking_history import (
    import_booking_history_csv,
    import_booking_history_json,
    render_booking_history_json,
    render_booking_history_text,
    summarize_booking_history,
)


BOOKING_HISTORY_CSV = (
    "listing_id,stay_date,occupancy_status,currency,adr,revenue,nights,source,evidence_ref,observed_at,channel,booking_ref,note\n"
    "demo-listing,2026-12-24,booked,EUR,200,,1,fixture,history:1,2026-06-22T10:00:00Z,airbnb,booking-1,holiday\n"
    "demo-listing,2026-12-25,booked,EUR,,420,2,fixture,history:1,2026-06-22T10:00:00Z,direct,booking-2,long stay\n"
    "demo-listing,2026-12-27,available,EUR,,,1,fixture,history:1,2026-06-22T10:00:00Z,,,\n"
    "demo-listing,2026-12-28,blocked,EUR,,,1,fixture,history:1,2026-06-22T10:00:00Z,,,owner hold\n"
)


class BookingHistoryTests(unittest.TestCase):
    def test_import_booking_history_csv_summarizes_adr_and_occupancy(self):
        result = import_booking_history_csv(BOOKING_HISTORY_CSV)

        self.assertTrue(result.ok)
        self.assertEqual(len(result.booking_history), 4)
        self.assertEqual(str(result.booking_history[1].adr), "210")

        summary = summarize_booking_history(result.booking_history)["summary"]
        self.assertEqual(summary["booked_nights"], 3)
        self.assertEqual(summary["available_nights"], 1)
        self.assertEqual(summary["blocked_nights"], 1)
        self.assertEqual(summary["occupancy_rate"], "0.7500")
        self.assertEqual(summary["revenue_by_currency"]["EUR"], "620")
        self.assertEqual(summary["adr_by_currency"]["EUR"], "206.67")

    def test_import_booking_history_json_accepts_bookings_key(self):
        payload = {
            "bookings": [
                {
                    "listing_id": "demo-listing",
                    "date": "2026-12-24",
                    "status": "booked",
                    "currency": "EUR",
                    "total_revenue": "300",
                    "nights": 2,
                    "source": "fixture",
                    "evidence_ref": "history:json",
                    "exported_at": "2026-06-22T10:00:00Z",
                }
            ]
        }

        result = import_booking_history_json(json.dumps(payload))

        self.assertTrue(result.ok)
        self.assertEqual(str(result.booking_history[0].adr), "150")

    def test_guest_private_columns_are_rejected(self):
        result = import_booking_history_csv(
            "listing_id,stay_date,occupancy_status,currency,adr,source,evidence_ref,observed_at,guest_name\n"
            "demo-listing,2026-12-24,booked,EUR,200,fixture,history:1,2026-06-22T10:00:00Z,Alice\n"
        )

        self.assertFalse(result.ok)
        self.assertIn("guest/private columns", result.errors[0].message)

    def test_non_booked_rows_cannot_carry_revenue(self):
        result = import_booking_history_csv(
            "listing_id,stay_date,occupancy_status,currency,revenue,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,available,EUR,200,fixture,history:1,2026-06-22T10:00:00Z\n"
        )

        self.assertFalse(result.ok)
        self.assertIn("only allowed for booked rows", result.errors[0].message)

    def test_renderers_are_read_only(self):
        result = import_booking_history_csv(BOOKING_HISTORY_CSV)

        json_payload = json.loads(render_booking_history_json(result.booking_history))
        text_payload = render_booking_history_text(result.booking_history)

        self.assertFalse(json_payload["writes_enabled"])
        self.assertEqual(json_payload["schema_version"], "ratelette.booking_history/v1")
        self.assertIn("Writes enabled: no", text_payload)


if __name__ == "__main__":
    unittest.main()

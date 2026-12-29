import unittest
from datetime import datetime, timezone

from ratelette.connectors.nowistay import NowistayError
from ratelette.connectors.pricelabs import PriceLabsError
from ratelette.live_preflight_reader import GcpLivePreflightReader, LivePreflightReadError
from ratelette.provider_preflight import check_provider_preflight


DATES = ["2026-12-24", "2026-12-25"]


class RecordingPriceLabsClient:
    def __init__(self, dates=DATES):
        self.dates = dates
        self.calls = []

    def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
        self.calls.append((pms, listing_id, reason, include_neighborhood))
        return {
            "listing_prices": {
                "data": [{
                    "id": listing_id,
                    "prices": [
                        {"date": day, "price": "190", "currency": "EUR"}
                        for day in self.dates
                    ],
                }]
            }
        }


class RecordingNowistayClient:
    def __init__(self):
        self.calls = []
        self.mode = "ok"
        self.receipts = [{
            "method": "GET", "route": "/public/v1/properties/999/calendar",
            "query": {"from": "2026-01-01", "to": "2026-01-01"}, "status": 200,
            "started_at": "2026-01-01T00:00:00+00:00",
            "completed_at": "2026-01-01T00:00:01+00:00", "response_sha256": "f" * 64,
        }]

    def calendar(self, *, property_id, window):
        self.calls.append((property_id, window.start, window.end))
        if self.mode == "error":
            raise NowistayError("private provider detail")
        observed = datetime.now(timezone.utc).isoformat()
        self.receipts.append({
            "method": "GET", "route": f"/public/v1/properties/{property_id}/calendar",
            "query": {"from": window.start, "to": window.end}, "status": 200,
            "started_at": observed, "completed_at": observed,
            "response_sha256": "a" * 64,
        })
        day = "2026-12-31" if self.mode == "wrong-date" else window.start
        return {
            "propertyId": int(property_id),
            "from": window.start,
            "to": window.end,
            "currency": "EUR",
            "days": [{
                "date": day,
                "availability": 1,
                "rate": 180,
                "minStay": 2,
                "maxStay": 30,
                "stopSell": False,
                "closedToArrival": False,
                "closedToDeparture": False,
                "restricted": False,
                "restrictionReasons": [],
            }],
        }

    def calendar_receipts(self):
        return list(self.receipts)


class GcpLivePreflightReaderTests(unittest.TestCase):
    def setUp(self):
        self.pricelabs = RecordingPriceLabsClient()
        self.nowistay = RecordingNowistayClient()
        self.reader = GcpLivePreflightReader(
            pricelabs_client=self.pricelabs,
            nowistay_client=self.nowistay,
            listing_id="demo-listing",
            pms="channex",
            property_id="987654",
        )

    def test_exact_date_rest_reads_feed_existing_live_preflight(self):
        nowistay, pricelabs = self.reader.read_current_state(
            pms="channex", listing_id="demo-listing", exact_dates=DATES
        )
        self.assertEqual([row["stay_date"] for row in nowistay["items"]], DATES)
        self.assertEqual([row["stay_date"] for row in pricelabs["items"]], DATES)
        self.assertNotIn("snapshot", pricelabs)
        self.assertEqual(self.pricelabs.calls, [("channex", "demo-listing", False, False)])
        self.assertEqual(
            self.nowistay.calls,
            [("987654", day, day) for day in DATES],
        )
        self.assertEqual(nowistay["source"], "nowistay-public-rest")
        self.assertEqual(nowistay["receipts"][0]["response_sha256"], "a" * 64)
        self.assertEqual(len(nowistay["receipts"]), len(DATES))
        self.assertEqual(
            [receipt["query"]["from"] for receipt in nowistay["receipts"]], DATES
        )
        self.assertTrue(
            check_provider_preflight(
                nowistay_state=nowistay,
                pricelabs_state=pricelabs,
                listing_id="demo-listing",
                pms="channex",
                exact_dates=DATES,
                plan_currencies={day: "EUR" for day in DATES},
                reference_date=datetime.now(timezone.utc).date(),
                max_evidence_age_days=0,
            )["ready"]
        )

    def test_scope_and_duplicate_dates_block_before_provider_calls(self):
        for listing, pms, dates in (
            ("other", "channex", DATES),
            ("demo-listing", "other", DATES),
            ("demo-listing", "channex", []),
            ("demo-listing", "channex", DATES * 4),
            ("demo-listing", "channex", [DATES[0], DATES[0]]),
            ("demo-listing", "channex", ["bad-date"]),
        ):
            with self.subTest(listing=listing, pms=pms, dates=dates), self.assertRaises(LivePreflightReadError):
                self.reader.read_current_state(pms=pms, listing_id=listing, exact_dates=dates)
        self.assertEqual(self.pricelabs.calls, [])
        self.assertEqual(self.nowistay.calls, [])

    def test_noncanonical_property_id_is_rejected_before_provider_calls(self):
        for property_id in ("0987654", "٠٩٨٧٦٥٤"):
            with self.subTest(property_id=property_id), self.assertRaises(ValueError):
                GcpLivePreflightReader(
                    pricelabs_client=self.pricelabs,
                    nowistay_client=self.nowistay,
                    listing_id="demo-listing",
                    pms="channex",
                    property_id=property_id,
                )
        self.assertEqual(self.pricelabs.calls, [])
        self.assertEqual(self.nowistay.calls, [])

    def test_nowistay_error_and_wrong_date_fail_closed_and_redacted(self):
        for mode in ("error", "wrong-date"):
            self.nowistay.mode = mode
            with self.subTest(mode=mode), self.assertRaises(LivePreflightReadError) as failure:
                self.reader.read_current_state(
                    pms="channex", listing_id="demo-listing", exact_dates=[DATES[0]]
                )
            self.assertNotIn("private provider detail", str(failure.exception))
        self.assertEqual(self.pricelabs.calls, [])

    def test_pricelabs_missing_date_fails_closed(self):
        self.pricelabs.dates = [DATES[0]]
        with self.assertRaisesRegex(LivePreflightReadError, "PriceLabs exact-date"):
            self.reader.read_current_state(
                pms="channex", listing_id="demo-listing", exact_dates=DATES
            )
        self.assertEqual(len(self.pricelabs.calls), 1)

    def test_pricelabs_provider_error_is_redacted(self):
        def fail_snapshot(**kwargs):
            raise PriceLabsError("private provider response")

        self.pricelabs.snapshot = fail_snapshot
        with self.assertRaises(LivePreflightReadError) as failure:
            self.reader.read_current_state(
                pms="channex", listing_id="demo-listing", exact_dates=[DATES[0]]
            )
        self.assertNotIn("private provider response", str(failure.exception))


if __name__ == "__main__":
    unittest.main()

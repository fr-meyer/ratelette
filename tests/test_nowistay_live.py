import unittest

from ratelette.connectors.nowistay import DateWindow
from ratelette.nowistay_live import (
    NOWISTAY_LIVE_SNAPSHOT_SCHEMA,
    fetch_nowistay_live_refresh,
)


class RecordingNowistayRestClient:
    def __init__(self):
        self.calls = []
        self.receipts = []

    def calendar(self, *, property_id, window):
        self.calls.append((property_id, window))
        call_number = len(self.calls)
        if call_number == 1:
            self.receipts.append(
                {
                    "method": "POST",
                    "route": "/public/oauth/token",
                    "query": {},
                    "status": 200,
                    "response_sha256": "0" * 64,
                    "started_at": "2026-06-22T10:00:00+00:00",
                    "completed_at": "2026-06-22T10:00:01+00:00",
                }
            )
        suffix = str(call_number)
        self.receipts.append(
            {
                "method": "GET",
                "route": f"/public/v1/properties/{property_id}/calendar",
                "query": {"from": window.start, "to": window.end},
                "status": 200,
                "response_sha256": ("a" if call_number == 1 else "b") * 64,
                "started_at": f"2026-06-22T10:00:0{suffix}+00:00",
                "completed_at": f"2026-06-22T10:00:0{call_number + 1}+00:00",
            }
        )
        return {
            "propertyId": int(property_id),
            "from": window.start,
            "to": window.end,
            "currency": "EUR",
            "days": [
                {
                    "date": window.start,
                    "availability": 1,
                    "rate": 180,
                    "minStay": 2,
                    "maxStay": 30,
                    "stopSell": False,
                    "closedToArrival": False,
                    "closedToDeparture": False,
                    "restricted": False,
                    "restrictionReasons": [],
                }
            ],
        }

    def calendar_receipts(self):
        return list(self.receipts)


class NowistayLiveTests(unittest.TestCase):
    def test_live_refresh_uses_calendar_receipt_completion(self):
        client = RecordingNowistayRestClient()

        result = fetch_nowistay_live_refresh(
            client,
            property_id="987654",
            listing_id="demo-listing",
            start="2026-12-01",
            end="2026-12-01",
        )

        self.assertEqual(result.observed_at.isoformat(), "2026-06-22T10:00:02+00:00")
        self.assertEqual(
            result.current_state.items[0].observed_at,
            "2026-06-22T10:00:02+00:00",
        )
        self.assertEqual([row["method"] for row in result.receipts], ["GET"])

    def test_live_refresh_uses_only_calendar_rest_operation(self):
        client = RecordingNowistayRestClient()

        result = fetch_nowistay_live_refresh(
            client,
            property_id="987654",
            listing_id="demo-listing",
            start="2026-12-01",
            end="2026-12-01",
        )

        self.assertTrue(result.ok)
        self.assertEqual(client.calls, [("987654", DateWindow("2026-12-01", "2026-12-01"))])
        payload = result.as_dict(include_snapshot=False)
        self.assertEqual(payload["schema_version"], NOWISTAY_LIVE_SNAPSHOT_SCHEMA)
        self.assertFalse(payload["writes_enabled"])
        self.assertNotIn("snapshot", payload)
        self.assertEqual(payload["asserted_operations"], ["calendar.get"])
        self.assertEqual(payload["provider_contract"]["transport"], "https-rest")
        self.assertEqual(payload["observed_at"], "2026-06-22T10:00:02+00:00")
        self.assertEqual(payload["current_state"]["summary"]["current_prices"], 1)
        self.assertEqual(payload["current_state"]["items"][0]["min_stay"], 2)
        self.assertTrue(payload["current_state"]["items"][0]["available"])
        self.assertEqual(payload["receipts"][0]["response_sha256"], "a" * 64)

    def test_reused_client_keeps_each_live_snapshot_receipts_request_scoped(self):
        client = RecordingNowistayRestClient()
        first = fetch_nowistay_live_refresh(
            client,
            property_id="987654",
            listing_id="demo-listing",
            start="2026-12-01",
            end="2026-12-01",
        )
        second = fetch_nowistay_live_refresh(
            client,
            property_id="987655",
            listing_id="demo-listing",
            start="2026-12-02",
            end="2026-12-02",
        )
        self.assertEqual(len(client.calendar_receipts()), 3)
        self.assertEqual(len(first.receipts), 1)
        self.assertEqual(len(second.receipts), 1)
        self.assertEqual(first.receipts[0]["method"], "GET")
        self.assertEqual(second.receipts[0]["method"], "GET")
        self.assertEqual(first.receipts[0]["response_sha256"], "a" * 64)
        self.assertEqual(second.receipts[0]["response_sha256"], "b" * 64)
        self.assertEqual(
            second.receipts[0]["route"],
            "/public/v1/properties/987655/calendar",
        )
        self.assertEqual(
            second.receipts[0]["query"],
            {"from": "2026-12-02", "to": "2026-12-02"},
        )
        self.assertEqual(first.observed_at.isoformat(), "2026-06-22T10:00:02+00:00")
        self.assertEqual(second.observed_at.isoformat(), "2026-06-22T10:00:03+00:00")

    def test_live_refresh_marks_restricted_calendar_rows_unavailable(self):
        client = RecordingNowistayRestClient()
        original = client.calendar

        def restricted(**kwargs):
            payload = original(**kwargs)
            payload["days"][0]["restricted"] = True
            payload["days"][0]["restrictionReasons"] = [
                {"code": "cut_off", "scope": "checkIn", "value": 1}
            ]
            return payload

        client.calendar = restricted
        result = fetch_nowistay_live_refresh(
            client,
            property_id="987654",
            listing_id="demo-listing",
            start="2026-12-01",
            end="2026-12-01",
        )
        self.assertTrue(result.ok)
        self.assertFalse(result.current_state.items[0].available)

    def test_live_refresh_rejects_invalid_window_before_provider_call(self):
        client = RecordingNowistayRestClient()
        with self.assertRaises(ValueError):
            fetch_nowistay_live_refresh(
                client,
                property_id="987654",
                listing_id="demo-listing",
                start="2026-12-02",
                end="2026-12-01",
            )
        self.assertEqual(client.calls, [])


if __name__ == "__main__":
    unittest.main()

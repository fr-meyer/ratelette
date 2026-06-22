import unittest

from ratelette.connectors.nowistay import NowistayClient, NowistayError
from ratelette.nowistay_live import (
    NOWISTAY_LIVE_SNAPSHOT_SCHEMA,
    NowistayReadOnlyToolTransport,
    fetch_nowistay_live_refresh,
)


class NowistayLiveTests(unittest.TestCase):
    def test_live_refresh_uses_only_named_read_only_tools(self):
        tool_calls = []

        def tool(name, payload):
            def _call(params):
                tool_calls.append({"tool": name, "params": params})
                return payload

            return _call

        transport = NowistayReadOnlyToolTransport(
            {
                "nowistay__get_property": tool("nowistay__get_property", {"id": "demo-property"}),
                "nowistay__get_calendar_ari": tool(
                    "nowistay__get_calendar_ari",
                    {
                        "days": [
                            {
                                "date": "2026-12-01",
                                "rate": 180,
                                "currency": "EUR",
                                "available": True,
                            }
                        ]
                    },
                ),
                "nowistay__list_bookings": tool("nowistay__list_bookings", []),
            }
        )
        client = NowistayClient(transport)

        result = fetch_nowistay_live_refresh(
            client,
            property_id="demo-property",
            listing_id="demo-listing",
            start="2026-12-01",
            end="2026-12-31",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertTrue(result.ok)
        payload = result.as_dict(include_snapshot=False)
        self.assertEqual(payload["schema_version"], NOWISTAY_LIVE_SNAPSHOT_SCHEMA)
        self.assertFalse(payload["writes_enabled"])
        self.assertNotIn("snapshot", payload)
        self.assertEqual(payload["current_state"]["summary"]["current_prices"], 1)
        self.assertEqual(
            [call["tool"] for call in transport.calls],
            [
                "nowistay__get_property",
                "nowistay__get_calendar_ari",
                "nowistay__get_calendar_ari",
                "nowistay__list_bookings",
            ],
        )
        self.assertEqual(
            [call["tool"] for call in tool_calls],
            [
                "nowistay__get_property",
                "nowistay__get_calendar_ari",
                "nowistay__get_calendar_ari",
                "nowistay__list_bookings",
            ],
        )

    def test_unmapped_operation_has_no_generic_fallback(self):
        transport = NowistayReadOnlyToolTransport({})

        with self.assertRaises(NowistayError):
            transport.call("channel_settings.get", {"property_id": "demo-property"})

    def test_missing_named_tool_fails_closed(self):
        transport = NowistayReadOnlyToolTransport({"nowistay__get_property": lambda params: {}})

        with self.assertRaises(NowistayError):
            transport.call("calendar.get", {"property_id": "demo-property", "start": "2026-12-01", "end": "2026-12-31"})

    def test_refresh_can_skip_reservation_probe(self):
        transport = NowistayReadOnlyToolTransport(
            {
                "nowistay__get_property": lambda params: {"id": params["property_id"]},
                "nowistay__get_calendar_ari": lambda params: {
                    "days": [{"date": "2026-12-01", "price": "180"}]
                },
            }
        )
        client = NowistayClient(transport)

        result = fetch_nowistay_live_refresh(
            client,
            property_id="demo-property",
            listing_id="demo-listing",
            start="2026-12-01",
            end="2026-12-31",
            observed_at="2026-06-22T10:00:00Z",
            include_reservations=False,
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.asserted_operations, ["property.get", "calendar.get", "rates.get"])


if __name__ == "__main__":
    unittest.main()

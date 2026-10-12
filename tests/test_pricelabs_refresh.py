import unittest

from ratelette.pricelabs_refresh import (
    PRICELABS_CURRENT_STATE_SCHEMA,
    fetch_pricelabs_live_refresh,
    normalize_pricelabs_snapshot,
)


class RecordingPriceLabsSnapshotClient:
    def __init__(self, snapshot):
        self.snapshot_payload = snapshot
        self.calls = []

    def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
        self.calls.append(
            {
                "pms": pms,
                "listing_id": listing_id,
                "reason": reason,
                "include_neighborhood": include_neighborhood,
            }
        )
        return self.snapshot_payload


class PriceLabsRefreshTests(unittest.TestCase):
    def test_normalizes_nested_listing_prices_to_current_prices(self):
        result = normalize_pricelabs_snapshot(
            {
                "schema_version": "ratelette.pricelabs.snapshot/v1",
                "listing_prices": {
                    "data": [
                        {
                            "id": "demo-listing",
                            "prices": [
                                {"date": "2026-12-01", "price": 180, "currency": "EUR", "reason": "base"},
                                {"stay_date": "2026-12-02", "recommended_price": "190"},
                            ],
                        }
                    ]
                },
            },
            pms="channex",
            listing_id="demo-listing",
            property_id="demo-property",
            observed_at="2026-06-22T10:00:00Z",
            evidence_ref="private-pricelabs.json",
        )

        self.assertTrue(result.ok)
        payload = result.as_dict()
        self.assertEqual(payload["schema_version"], PRICELABS_CURRENT_STATE_SCHEMA)
        self.assertFalse(payload["writes_enabled"])
        self.assertFalse(payload["provider_writes_enabled"])
        self.assertEqual(payload["summary"]["items"], 2)
        self.assertEqual(payload["summary"]["current_prices"], 2)
        self.assertEqual(payload["summary"]["date_window"]["start"], "2026-12-01")
        self.assertEqual(result.items[0].reason, "base")
        self.assertEqual(result.current_prices[1].price, 190)

    def test_empty_listing_prices_fail_closed(self):
        result = normalize_pricelabs_snapshot(
            {"listing_prices": {"data": []}},
            pms="channex",
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
        )

        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].index, 0)
        self.assertIn("no PriceLabs listing price rows", result.errors[0].message)

    def test_live_refresh_asserts_contract_and_calls_snapshot(self):
        client = RecordingPriceLabsSnapshotClient(
            {
                "schema_version": "ratelette.pricelabs.snapshot/v1",
                "listing_prices": {"prices": [{"date": "2026-12-01", "price": 180}]},
            }
        )

        result = fetch_pricelabs_live_refresh(
            client,
            pms="channex",
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
            reason=True,
            include_neighborhood=True,
        )

        self.assertTrue(result.ok)
        self.assertEqual(
            result.asserted_operations,
            ["listing.get", "overrides.get", "listing_prices.get", "neighborhood_data.get"],
        )
        self.assertEqual(
            client.calls,
            [
                {
                    "pms": "channex",
                    "listing_id": "demo-listing",
                    "reason": True,
                    "include_neighborhood": True,
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()

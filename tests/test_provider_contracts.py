import unittest

from ratelette.provider_contracts import (
    PROVIDER_NOWISTAY,
    PROVIDER_PRICELABS,
    UnsafeProviderRefreshOperation,
    assert_provider_refresh_operation,
    assert_provider_refresh_route,
    provider_refresh_contract,
    refresh_contracts_payload,
)


class ProviderRefreshContractTests(unittest.TestCase):
    def test_pricelabs_contract_allows_only_read_operations(self):
        for operation in (
            "listings.list",
            "listing.get",
            "overrides.get",
            "listing_prices.get",
            "neighborhood_data.get",
        ):
            with self.subTest(operation=operation):
                assert_provider_refresh_operation(PROVIDER_PRICELABS, operation)

        for operation in (
            "overrides.update",
            "listing_prices.set",
            "calendar.patch",
            "prices.write",
        ):
            with self.subTest(operation=operation), self.assertRaises(UnsafeProviderRefreshOperation):
                assert_provider_refresh_operation(PROVIDER_PRICELABS, operation)

    def test_nowistay_contract_allows_only_calendar_read(self):
        assert_provider_refresh_operation(PROVIDER_NOWISTAY, "calendar.get")
        for operation in (
            "property.get",
            "rates.get",
            "reservations.list",
            "channel_settings.get",
            "calendar.update",
        ):
            with self.subTest(operation=operation), self.assertRaises(UnsafeProviderRefreshOperation):
                assert_provider_refresh_operation(PROVIDER_NOWISTAY, operation)

    def test_contracts_allow_only_named_https_routes(self):
        allowed = {
            PROVIDER_PRICELABS: (
                "GET /v1/listings",
                "POST /v1/listing_prices",
            ),
            PROVIDER_NOWISTAY: (
                "POST /public/oauth/token",
                "GET /public/v1/properties/{property_id}/calendar",
            ),
        }
        for provider, routes in allowed.items():
            for route in routes:
                with self.subTest(provider=provider, route=route):
                    assert_provider_refresh_route(provider, route)
        for provider, route in (
            (PROVIDER_NOWISTAY, "PATCH /public/v1/properties/{property_id}/calendar"),
            (PROVIDER_NOWISTAY, "POST /public/v1/bookings"),
            (PROVIDER_PRICELABS, "POST /v1/listings/{listing_id}/overrides"),
            (PROVIDER_PRICELABS, "gateway tools/invoke"),
        ):
            with self.subTest(provider=provider, route=route), self.assertRaises(UnsafeProviderRefreshOperation):
                assert_provider_refresh_route(provider, route)

    def test_contract_payload_is_rest_only(self):
        payload = refresh_contracts_payload()
        self.assertEqual(payload["schema_version"], "ratelette.provider_refresh_contract/v2")
        self.assertEqual(payload["transport"], "https-rest")
        self.assertFalse(payload["writes_enabled"])
        self.assertFalse(payload["provider_writes_enabled"])
        self.assertEqual(len(payload["contracts"]), 2)
        for contract in payload["contracts"]:
            self.assertFalse(contract["writes_enabled"])
            self.assertFalse(contract["provider_writes_enabled"])
            self.assertFalse(contract["generic_invocation_allowed"])
            self.assertEqual(contract["transport"], "https-rest")
            self.assertTrue(all(route.startswith("GET ") or route.startswith("POST ") for route in contract["allowed_routes"]))

    def test_unknown_provider_is_rejected(self):
        with self.assertRaises(UnsafeProviderRefreshOperation):
            provider_refresh_contract("airbnb")


if __name__ == "__main__":
    unittest.main()

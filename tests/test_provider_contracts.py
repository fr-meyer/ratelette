import unittest

from ratelette.provider_contracts import (
    PROVIDER_NOWISTAY,
    PROVIDER_PRICELABS,
    UnsafeProviderRefreshOperation,
    assert_provider_refresh_mcp_tool,
    assert_provider_refresh_operation,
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
            with self.subTest(operation=operation):
                with self.assertRaises(UnsafeProviderRefreshOperation):
                    assert_provider_refresh_operation(PROVIDER_PRICELABS, operation)

    def test_nowistay_contract_allows_only_read_operations(self):
        for operation in (
            "property.get",
            "calendar.get",
            "rates.get",
            "reservations.list",
            "channel_settings.get",
        ):
            with self.subTest(operation=operation):
                assert_provider_refresh_operation(PROVIDER_NOWISTAY, operation)

        for operation in (
            "calendar.update",
            "rates.set",
            "reservations.cancel",
            "guest_message.create",
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(UnsafeProviderRefreshOperation):
                    assert_provider_refresh_operation(PROVIDER_NOWISTAY, operation)

    def test_contracts_reject_generic_gateway_tools(self):
        for provider in (PROVIDER_PRICELABS, PROVIDER_NOWISTAY):
            for tool_name in (
                "gateway__tools_invoke",
                "gateway.tools.invoke",
                "gateway_runtime__invoke_tool",
            ):
                with self.subTest(provider=provider, tool_name=tool_name):
                    with self.assertRaises(UnsafeProviderRefreshOperation):
                        assert_provider_refresh_mcp_tool(provider, tool_name)

    def test_contracts_reject_write_capable_tools(self):
        rejected = {
            PROVIDER_PRICELABS: (
                "pricelabs__update_overrides",
                "pricelabs__set_prices",
            ),
            PROVIDER_NOWISTAY: (
                "nowistay__update_calendar_ari",
                "nowistay__set_rates",
            ),
        }
        for provider, tools in rejected.items():
            for tool_name in tools:
                with self.subTest(provider=provider, tool_name=tool_name):
                    with self.assertRaises(UnsafeProviderRefreshOperation):
                        assert_provider_refresh_mcp_tool(provider, tool_name)

    def test_contract_payload_is_read_only(self):
        payload = refresh_contracts_payload()

        self.assertEqual(payload["schema_version"], "ratelette.provider_refresh_contract/v1")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(len(payload["contracts"]), 2)
        for contract in payload["contracts"]:
            self.assertFalse(contract["writes_enabled"])
            self.assertFalse(contract["generic_gateway_invocation_allowed"])

    def test_unknown_provider_is_rejected(self):
        with self.assertRaises(UnsafeProviderRefreshOperation):
            provider_refresh_contract("airbnb")


if __name__ == "__main__":
    unittest.main()

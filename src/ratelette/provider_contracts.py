from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from ratelette.connectors.nowistay import READ_ONLY_MCP_TOOLS as NOWISTAY_READ_ONLY_MCP_TOOLS
from ratelette.connectors.nowistay import READ_ONLY_OPERATIONS as NOWISTAY_READ_ONLY_OPERATIONS


PROVIDER_REFRESH_CONTRACT_SCHEMA = "ratelette.provider_refresh_contract/v1"

PROVIDER_PRICELABS = "pricelabs"
PROVIDER_NOWISTAY = "nowistay"

PRICELABS_READ_ONLY_OPERATIONS = frozenset(
    {
        "listings.list",
        "listing.get",
        "overrides.get",
        "listing_prices.get",
        "neighborhood_data.get",
    }
)

PRICELABS_READ_ONLY_MCP_TOOLS = frozenset(
    {
        "pricelabs__listings",
        "pricelabs__get_listing",
        "pricelabs__get_overrides",
        "pricelabs__get_listing_prices",
        "pricelabs__get_neighborhood_data",
    }
)

GENERIC_GATEWAY_TOOLS = frozenset(
    {
        "gateway__tools_invoke",
        "gateway.tools.invoke",
        "gateway/tools/invoke",
        "tools.invoke",
        "tools/invoke",
    }
)

WRITE_TOKENS = frozenset(
    {
        "apply",
        "cancel",
        "confirm",
        "create",
        "delete",
        "message",
        "mutate",
        "patch",
        "post",
        "publish",
        "put",
        "set",
        "sync",
        "update",
        "upload",
        "write",
    }
)


class UnsafeProviderRefreshOperation(RuntimeError):
    pass


@dataclass(frozen=True)
class ProviderRefreshContract:
    provider: str
    allowed_operations: frozenset[str]
    allowed_mcp_tools: frozenset[str]

    def assert_operation(self, operation: str) -> None:
        normalized = normalize_name(operation)
        if contains_write_token(normalized):
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} operation is write-capable and outside the read-only refresh contract: {operation}"
            )
        if normalized not in self.allowed_operations:
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} operation is not in the read-only refresh contract: {operation}"
            )

    def assert_mcp_tool(self, tool_name: str) -> None:
        normalized = normalize_name(tool_name)
        if is_generic_gateway_tool(normalized):
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} refresh must not use generic Gateway invocation: {tool_name}"
            )
        if contains_write_token(normalized):
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} MCP tool is write-capable and outside the read-only refresh contract: {tool_name}"
            )
        if normalized not in self.allowed_mcp_tools:
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} MCP tool is not in the read-only refresh contract: {tool_name}"
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PROVIDER_REFRESH_CONTRACT_SCHEMA,
            "provider": self.provider,
            "mode": "read-only",
            "writes_enabled": False,
            "allowed_operations": sorted(self.allowed_operations),
            "allowed_mcp_tools": sorted(self.allowed_mcp_tools),
            "generic_gateway_invocation_allowed": False,
        }


PRICELABS_REFRESH_CONTRACT = ProviderRefreshContract(
    provider=PROVIDER_PRICELABS,
    allowed_operations=PRICELABS_READ_ONLY_OPERATIONS,
    allowed_mcp_tools=PRICELABS_READ_ONLY_MCP_TOOLS,
)

NOWISTAY_REFRESH_CONTRACT = ProviderRefreshContract(
    provider=PROVIDER_NOWISTAY,
    allowed_operations=frozenset(NOWISTAY_READ_ONLY_OPERATIONS),
    allowed_mcp_tools=frozenset(NOWISTAY_READ_ONLY_MCP_TOOLS),
)

CONTRACTS = {
    PROVIDER_PRICELABS: PRICELABS_REFRESH_CONTRACT,
    PROVIDER_NOWISTAY: NOWISTAY_REFRESH_CONTRACT,
}


def provider_refresh_contract(provider: str) -> ProviderRefreshContract:
    normalized = normalize_name(provider)
    try:
        return CONTRACTS[normalized]
    except KeyError as exc:
        raise UnsafeProviderRefreshOperation(f"unknown provider refresh contract: {provider}") from exc


def assert_provider_refresh_operation(provider: str, operation: str) -> None:
    provider_refresh_contract(provider).assert_operation(operation)


def assert_provider_refresh_mcp_tool(provider: str, tool_name: str) -> None:
    provider_refresh_contract(provider).assert_mcp_tool(tool_name)


def refresh_contracts_payload(contracts: Iterable[ProviderRefreshContract] = CONTRACTS.values()) -> dict[str, Any]:
    normalized = list(contracts)
    return {
        "schema_version": PROVIDER_REFRESH_CONTRACT_SCHEMA,
        "mode": "read-only",
        "writes_enabled": False,
        "contracts": [contract.as_dict() for contract in normalized],
    }


def normalize_name(value: str) -> str:
    return str(value).strip().lower()


def contains_write_token(value: str) -> bool:
    normalized = value.replace("-", "_").replace("/", "_").replace(".", "_")
    tokens = [token for token in normalized.split("_") if token]
    return any(token in WRITE_TOKENS for token in tokens)


def is_generic_gateway_tool(value: str) -> bool:
    normalized = normalize_name(value)
    if normalized in GENERIC_GATEWAY_TOOLS:
        return True
    return "gateway" in normalized and "invoke" in normalized

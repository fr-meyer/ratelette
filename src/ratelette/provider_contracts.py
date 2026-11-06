from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from ratelette.connectors.nowistay import READ_ONLY_OPERATIONS as NOWISTAY_READ_ONLY_OPERATIONS


PROVIDER_REFRESH_CONTRACT_SCHEMA = "ratelette.provider_refresh_contract/v2"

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

PRICELABS_READ_ONLY_ROUTES = frozenset(
    {
        "GET /v1/listings",
        "GET /v1/listings/{listing_id}",
        "GET /v1/listings/{listing_id}/overrides",
        "POST /v1/listing_prices",
        "GET /v1/neighborhood_data",
    }
)

NOWISTAY_READ_ONLY_ROUTES = frozenset(
    {
        "POST /public/oauth/token",
        "GET /public/v1/properties/{property_id}/calendar",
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
    allowed_routes: frozenset[str]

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

    def assert_route(self, route: str) -> None:
        normalized = " ".join(str(route).strip().split())
        if not normalized:
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} route is required by the read-only refresh contract"
            )
        method, _, path = normalized.partition(" ")
        if contains_write_token(method) or contains_write_token(path):
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} route is write-capable and outside the read-only refresh contract: {route}"
            )
        if normalized not in self.allowed_routes:
            raise UnsafeProviderRefreshOperation(
                f"{self.provider} route is not in the read-only refresh contract: {route}"
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PROVIDER_REFRESH_CONTRACT_SCHEMA,
            "provider": self.provider,
            "mode": "read-only",
            "transport": "https-rest",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "allowed_operations": sorted(self.allowed_operations),
            "allowed_routes": sorted(self.allowed_routes),
            "generic_invocation_allowed": False,
        }


PRICELABS_REFRESH_CONTRACT = ProviderRefreshContract(
    provider=PROVIDER_PRICELABS,
    allowed_operations=PRICELABS_READ_ONLY_OPERATIONS,
    allowed_routes=PRICELABS_READ_ONLY_ROUTES,
)

NOWISTAY_REFRESH_CONTRACT = ProviderRefreshContract(
    provider=PROVIDER_NOWISTAY,
    allowed_operations=frozenset(NOWISTAY_READ_ONLY_OPERATIONS),
    allowed_routes=NOWISTAY_READ_ONLY_ROUTES,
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


def assert_provider_refresh_route(provider: str, route: str) -> None:
    provider_refresh_contract(provider).assert_route(route)


def refresh_contracts_payload(
    contracts: Iterable[ProviderRefreshContract] = CONTRACTS.values(),
) -> dict[str, Any]:
    normalized = list(contracts)
    return {
        "schema_version": PROVIDER_REFRESH_CONTRACT_SCHEMA,
        "mode": "read-only",
        "transport": "https-rest",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "contracts": [contract.as_dict() for contract in normalized],
    }


def normalize_name(value: str) -> str:
    return str(value).strip().lower()


def contains_write_token(value: str) -> bool:
    normalized = value.replace("-", "_").replace("/", "_").replace(".", "_")
    tokens = [token for token in normalized.split("_") if token]
    return any(token in WRITE_TOKENS for token in tokens)

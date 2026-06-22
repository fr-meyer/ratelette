# PR-024 Spec - Read-Only Provider Refresh Contracts

## Objective

Formalize the future live-caller boundary for read-only PriceLabs and Nowistay refresh adapters.

## Context

Ratelette can normalize private exports and already has provider-specific read-only connector allowlists. Before adding practical live refresh adapters, the shared contract should reject generic Gateway invocation and write-capable operations in one reusable place.

## Acceptance

- Shared provider refresh contracts are versioned as `ratelette.provider_refresh_contract/v1`.
- PriceLabs and Nowistay contracts list allowed read-only operations and tool names.
- Generic Gateway invocation tools are rejected.
- Write-capable operation/tool names are rejected.
- Documentation explains that future live adapters must satisfy the contract before invoking providers.

## Out Of Scope

- Live provider invocation implementation.
- Provider writes.
- Apply command.
- Real provider payloads.

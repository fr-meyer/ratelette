# PR-006 Spec - Nowistay Read-Only Adapter

## Objective

Add a transport-agnostic Nowistay read-only adapter without binding Ratelette to unverified live MCP tool names.

## User Need

Ratelette needs Nowistay availability/rate/calendar evidence to compare PriceLabs recommendations against the actual PMS/channel state. Since Nowistay can control real sellability and rates, the first adapter must reject write operations by design.

## Acceptance Criteria

- Internal read-only operation names are defined.
- Adapter snapshot uses property, calendar, rates, reservations, and channel settings reads.
- Write-like operations are rejected.
- Tests run without network, MCP access, or real property data.
- Documentation states that live tool-name mapping is deferred until verified.

## Out Of Scope

- Live Nowistay MCP calls.
- API credential handling.
- Production calendar/rate writes.
- Guest messaging.
- Real provider payload persistence.

# PR-018 Spec - Read-Only Live Refresh Adapters

## Objective

Add a safe Nowistay read-only refresh path that turns private exported current-state payloads into Ratelette evidence without introducing provider writes or generic production tool invocation.

## User Need

Ratelette needs fresher current-state evidence than old worksheet exports before its review-only plans can be trusted. Nowistay is authorized in the operating environment, but a direct production PMS call path should be narrow, auditable, and explicitly read-only.

## Acceptance Criteria

- CLI supports `ratelette snapshot --nowistay-export ...`.
- The snapshot command requires a listing identifier and observed timestamp.
- Calendar/ARI rows normalize into versioned `ratelette.nowistay.current_state/v1` JSON.
- Rows with prices also render as Ratelette current-price CSV evidence.
- Empty, malformed, or invalid payloads fail closed and return a non-zero exit code.
- The Nowistay connector records a narrow MCP tool allowlist for future runtime callers.
- Generic tool invocation and write-capable Nowistay tools are rejected by tests.
- Synthetic tests cover normalizer, CLI, and allowlist behavior.
- Real provider payloads and generated private reports stay under ignored storage.

## Out Of Scope

- Direct live Nowistay calls from the Ratelette CLI.
- Generic Gateway `/tools/invoke` use against production PMS operations.
- PriceLabs or Airbnb refresh changes.
- Provider writes.
- Approval ledger persistence.
- Committed real operational exports, screenshots, reservation data, or listing IDs.

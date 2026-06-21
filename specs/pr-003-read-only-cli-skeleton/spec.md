# PR-003 Spec - Read-Only CLI Skeleton

## Objective

Create the first Ratelette CLI shape without provider access or production writes.

## User Need

Ratelette should become an automation CLI, but pricing changes affect real money. The first CLI must make the safe command vocabulary visible while keeping all behavior read-only.

## Acceptance Criteria

- A Python package skeleton exists under `src/ratelette`.
- The `ratelette` console script is declared.
- `snapshot`, `analyze`, `plan`, and `diff` commands exist.
- Every command reports read-only mode and `writes_enabled=false`.
- There is no `apply` command.
- Unit tests cover the command surface.

## Out Of Scope

- PriceLabs API calls.
- Nowistay MCP calls.
- Airbnb browser automation.
- Snapshot storage.
- Pricing calculations.
- Approval/audit workflow.
- Any provider write path.

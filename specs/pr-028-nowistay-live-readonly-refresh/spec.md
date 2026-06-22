# PR-028 Spec - Nowistay Live Read-Only Refresh Caller

## Objective

Add a live-ready Nowistay refresh caller that can be bound to named read-only Nowistay runtime tools without introducing generic Gateway invocation or provider writes.

## Context

PR-018 added export-based Nowistay normalization and a narrow internal operation allowlist. PR-024 added shared provider refresh contracts. Ratelette now needs the runtime-facing glue that can call approved Nowistay tools when an environment provides them.

The current Codex/OpenClaw runtime for this task does not expose a Nowistay MCP connector, so this PR must remain tool-transport-level and synthetic-test-backed.

## Acceptance

- A runtime transport maps internal Nowistay operations only to approved named tools.
- Generic Gateway invocation is not used.
- `channel_settings.get` is not called live because no approved named tool mapping exists yet.
- A live refresh function collects property, calendar, rates, and optional reservations.
- Calendar evidence normalizes into `ratelette.nowistay.current_state/v1` current-price evidence.
- Synthetic tests cover the safe mapping and refusal behavior.

## Out Of Scope

- Nowistay writes or mutations.
- Direct CLI invocation of OpenClaw/MCP tools.
- Real Nowistay payloads in git.
- PriceLabs, Airbnb, booking import, or apply changes.

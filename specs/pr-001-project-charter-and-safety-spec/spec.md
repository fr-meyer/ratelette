# PR-001 Spec - Project Charter And Safety Spec

## Objective

Create Ratelette's local Speculoos project foundation before any real writer code exists.

## User Need

Ratelette will eventually help operate real production prices. Mistakes can directly affect revenue and guest bookings, so the safety contract must exist before implementation starts.

## Acceptance Criteria

- The project objective is clear.
- The per-date local min/target/max model is documented.
- Airbnb price-tip anchoring is documented as a bounded target signal.
- Price history storage is private by design.
- Production-write gates are documented.
- No live writer code is included.

## Out Of Scope

- Provider writes.
- Public repo creation.
- GitHub Project creation.
- Vibe task creation.
- Live PriceLabs, Nowistay, or Airbnb changes.

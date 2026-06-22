# PR-028 Plan

1. Add a `nowistay_live` module with a runtime-bindable read-only tool transport.
2. Assert both the existing Nowistay operation allowlist and the shared provider refresh contract.
3. Implement a live refresh function for property, calendar, rates, and optional reservations.
4. Normalize calendar payloads into the existing Nowistay current-state evidence shape.
5. Document the live adapter and why direct CLI generic invocation remains out of scope.
6. Add synthetic tests and run the standard validation stack.

# PR-038 Spec - Disabled PriceLabs Writer Adapter

## Objective

Add a separate PriceLabs writer adapter behind hard gates, using mocked tests only.

## Acceptance

- Keep the read-only PriceLabs client unchanged.
- Add a writer adapter that defaults disabled.
- Require `writes_enabled=true` and a complete `PriceLabsLiveWriteGate` before transport calls.
- Support only fixed date-specific override payloads from PR-037.
- Use fake transport in tests; no production calls and no stored credentials.

## Out Of Scope

- CLI live apply.
- Production writes.
- API key storage.
- Production pilot.

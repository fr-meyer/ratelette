# PR-035 Spec - Disabled Dry-Run Apply Skeleton

## Objective

Add an `apply` command that is visibly present but disabled for live provider writes. The only supported behavior is local dry-run artifact generation.

## Context

PR-034 documented the future write-path design. The next safe step is a dry-run execution envelope so future writer work can be reviewed against concrete artifacts before any provider write adapter exists.

## Acceptance

- `ratelette apply` without `--dry-run` refuses with a clear approval-gate message.
- `ratelette apply --dry-run --plan ... --output-dir ...` writes local artifacts.
- Dry-run artifacts include `writes_enabled=false`, `provider_writes_enabled=false`, and no write endpoint.
- Dry-run output does not require live write credentials.
- Documentation says dry run is evidence only and does not approve live apply.

## Out Of Scope

- Provider write adapters.
- Live apply mode.
- PriceLabs or Nowistay write credentials.
- Production pilot.

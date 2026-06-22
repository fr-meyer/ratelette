# PR-033 Spec - Private Daily Workflow

## Objective

Add a private daily workflow manifest for read-only snapshot, analysis, strategy, and report-pack steps.

## Context

Ratelette now has live read-only refresh callers, Airbnb capture templates, booking history imports, generated ranges, strategy ranges, and report packs. The missing operational layer is a repeatable daily checklist of commands and artifact paths that can be stored privately.

## Acceptance

- Build a schema-versioned daily workflow manifest.
- Include private artifact paths under a run-date directory.
- Include read-only PriceLabs snapshot, Airbnb capture-template, generated-ranges, strategy-ranges, and report-pack steps.
- Mark every step with `provider_writes_enabled: false`.
- Render text and JSON.
- Optionally write the workflow JSON to a private path.

## Out Of Scope

- Scheduling/cron.
- Provider writes.
- Secret values in manifests.
- Real provider outputs in git.
- Any `apply` command.

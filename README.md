# Ratelette

Ratelette is a CLI for reviewing short-term rental prices using Airbnb, Nowistay and PriceLabs evidence.

The first objective is deliberately narrow:

- collect read-only pricing, market, availability, discount, and booking evidence;
- maintain a per-open-date `local_min`, `target`, and `local_max` price range;
- use Airbnb price tips as bounded target anchors when they are compatible with the safe range;
- preserve per-date pricing history before proposing changes;
- produce reviewable plans, diffs, and audit logs before any production write exists.

Ratelette must not start as an autonomous pricing writer. Production writes are out of scope until a later explicitly approved Speculoos task.

## Current State

The read-only CLI collects and compares pricing evidence. The [supervised pilot runner](docs/pilot-guarded-runner.md) binds one exact owner decision to one guarded attempt. It defaults to disabled. The [native approval adapter](docs/pilot-native-ingress.md) and [fixed starter](docs/pilot-native-starter.md) support offline rehearsal only. Live native dispatch and provider submission are locked, and this repository installs no channel listener or scheduled write.

[Pullfrog review](docs/hosted-review-loop.md) covers the exact PR revision and its base before merging into `dev`.

The six-month review now checks both provider calendars and rebuilds the approval package before reporting success. Use the [offline receipt verifier](docs/review-receipt.md) to check a saved run without contacting either provider.

The [offline pilot assessment](docs/pilot-assurance.md) compares redacted draft, ownership and guest quote evidence with a sealed attempt. A recorded conflict survives a restart. Even matching evidence requires manual review.

## CLI Shape

The initial CLI surface is read-only:

```bash
ratelette snapshot
ratelette analyze
ratelette plan
ratelette diff
ratelette pack
ratelette apply --dry-run
ratelette apply --live-gate
ratelette apply --evidence-report
```

`ratelette apply` is intentionally disabled for live writes. Its supported modes write local evidence artifacts and keep `provider_writes_enabled=false`. Provider writes are deferred to a later explicitly approved run.

The first provider connectors are also read-only. See `docs/pricelabs-readonly.md` and `docs/nowistay-readonly.md`.

Private Nowistay read-only exports can be normalized into current-price evidence. See `docs/nowistay-readonly-refresh.md`.

Airbnb price tips start as evidence ingestion, not browser automation. See `docs/airbnb-evidence.md`.

Per-date local pricing guardrails are modeled as `local_min`, `target`, and `local_max` ranges. See `docs/price-ranges.md`.

Range CSV/JSON import and normalized export helpers are documented in `docs/range-import-export.md`.

Current/exported prices can be compared against local ranges with the report shape in `docs/price-comparison.md`.

Airbnb price-tip evidence can be reconciled against local ranges without auto-following tips. See `docs/airbnb-tip-reconciliation.md`.

Review-only plan/diff envelopes are documented in `docs/plan-diff-envelope.md`.

Private local evidence workspaces are supported for ignored CSV/JSON source files. See `docs/private-evidence-workspace.md`.

Read-only recommendation plans can turn local reports into review-only target changes. See `docs/recommendation-plans.md`.

Prioritized review reports group review-only plans by urgency, risk, date context, and reason. See `docs/prioritized-review-reports.md`.

Evidence trust reports classify private bundles as reviewable or not reviewable before planning. See `docs/evidence-trust.md`.

Local approval decisions can be recorded as audit-only JSONL entries. See `docs/approval-audit-ledger.md`.

Current-state report packs regenerate trust, comparison, plan, and prioritized review outputs into ignored private storage. See `docs/current-state-report-pack.md`.

Append-only local price history stores preserve previous trusted current prices before later approval/write workflows. See `docs/price-history-store.md`.

Plan safety policy marks review-only plans as reviewable or approval-blocked based on previous-state and delta rules. See `docs/plan-safety-policy.md`.

Approval-ready exports package a plan, safety status, evidence links, risk flags, and approval form stub for private human review. See `docs/approval-ready-export.md`.

Provider refresh contracts define the read-only PriceLabs/Nowistay live-caller boundary and reject generic invocation/write-capable tools. See `docs/provider-refresh-contracts.md`.

Disabled dry-run apply artifacts preview future execution envelopes without provider writes. See `docs/dry-run-apply.md`.

The PriceLabs write contract documents the future date-specific override boundary and approval gates. See `docs/pricelabs-write-contract.md`.

The disabled PriceLabs writer adapter is separated from the read-only connector and remains behind hard approval gates. See `docs/pricelabs-writer.md`.

Live apply gate reports validate approval, safety, current-state freshness, exact scope, and after-snapshot prerequisites without provider execution. See `docs/live-apply-gate.md`.

Apply evidence reports compare local before/after state files and produce manual rollback instructions without provider execution. See `docs/apply-evidence.md`.

## Publication Policy

Ratelette should stay private while the safety-critical pricing core is being built.

- GitHub visibility: private.
- GitHub Project: private and linked only after the private repository exists.
- License: proprietary / all rights reserved for now; no open-source license is granted.
- Future public release: only after separating harmless reusable code from operational strategy, production traces, provider payloads, and account-specific behavior.

## Safety Rule

No live PriceLabs, Nowistay, or Airbnb pricing update should be made directly from chat or raw LLM output. Future write paths must require a fresh snapshot, policy validation, human approval, before/after evidence, and an audit log.

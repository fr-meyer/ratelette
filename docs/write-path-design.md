# Write Path Design

This document describes the checks for a proposed pricing change. The CLI
only generates local evidence. The [PriceLabs writer](pricelabs-writer.md)
and [guarded pilot runner](pilot-guarded-runner.md) are separate components
and are disabled by default.

## Current Status

- [`--dry-run`](dry-run-apply.md) previews the proposed request.
- [`--live-gate`](live-apply-gate.md) checks the plan, scope and supplied snapshots.
- [`--evidence-report`](apply-evidence.md) compares local before and after evidence.
- None of these modes sends an update or changes a provider setting.
- Approval exports and ledgers alone cannot authorize execution.

## Required checks before live use

Any proposal to activate a writer must establish all of the following.

- explicit owner approval for that PR and provider;
- a verified private deployment target with restricted access to live activation settings and operating records;
- provider read-after-write contract documented;
- dry-run output matches the approval-ready plan schema;
- safety policy blocks stale evidence, missing current state, missing approval, and large unreviewed deltas;
- approval ledger entry references the exact plan ID and evidence package;
- after-snapshot command exists and is required;
- rollback evidence path is documented;
- production pilot scope is small, dated, and reversible;
- no secret value is stored in repo files, memory notes, chat logs, or workflow manifests.

## Future Apply Architecture

The future apply path should be split into four layers:

1. Plan input: immutable approved plan envelope.
2. Execution envelope: provider-neutral dry-run/apply request with approval, safety, and current-state hashes.
3. Provider writer: one narrow adapter per provider, behind explicit gates.
4. Evidence capture: after-snapshot plus rollback/verification evidence.

The provider writer must not consume loose target rows directly. It must consume an execution envelope that already proves:

- `writes_enabled` is explicitly true for an approved run;
- the plan has an approval ledger entry;
- current-state evidence is fresh enough;
- generated diffs match the approved plan;
- each target date/listing is in scope;
- large deltas have named approval.

## Dry Run

Dry run should be implemented before any write adapter. A dry run may:

- validate an approval-ready plan;
- render provider-specific payloads;
- render a per-date execution checklist;
- record expected after-snapshot checks.

A dry run must not:

- call provider write endpoints;
- mutate provider settings;
- require live write credentials;
- imply approval for a later live apply.

## After-Snapshot Requirement

Every future live apply must require an after-snapshot step that captures trusted current state after the provider write. The after-snapshot must record:

- provider source;
- listing/property;
- observed timestamp;
- target dates;
- current provider prices after the write;
- evidence reference to the approved plan and execution envelope.

If after-snapshot capture fails, the run should be flagged as unresolved and require manual review before any further write.

## Rollback Evidence

Rollback should be evidence-first. A future write-capable design should retain:

- previous current-state snapshot;
- approved plan envelope;
- provider payload sent;
- provider response metadata;
- after-snapshot;
- manual rollback instructions for each provider.

Rollback automation is not approved by this design spec.

## Production Pilot Gate

The first production pilot should be a separate PR and should include:

- exact provider and listing;
- exact date range;
- maximum number of date cells;
- maximum per-cell delta;
- named human approval;
- after-snapshot proof;
- rollback notes;
- post-run audit report.

Keep live activation settings, approval records and provider evidence private.
The public source supports planning and review. Keep runtime activation
disabled. Merging a change cannot authorize a live pilot. The trusted operator
must configure an exact allowed stay date and obtain a
[separate owner decision](pilot-live-approval.md). Closed or unapproved
stays remain blocked.

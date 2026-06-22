# Write Path Design

This document defines the future Ratelette write path. Provider writes remain out of scope. The current code may include disabled/dry-run behavior, but write-capable adapters require a later explicitly approved Speculoos task.

## Current Status

- Provider writes are disabled.
- `ratelette apply` supports local `--dry-run` artifacts only.
- No production write adapter is implemented.
- No provider settings are changed by Ratelette.
- Approval exports and ledgers are review artifacts, not execution authority.

## Required Gates Before Any Write-Capable Adapter

Before Ratelette can include a provider writer, a future PR must prove all of these:

- explicit Example Owner approval for that PR and provider;
- private repository target confirmed;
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

Until that pilot PR is explicitly approved, Ratelette remains a private planning and review tool.

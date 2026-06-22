# PR-026 Spec - Speculoos Milestone Closeout

## Objective

Close the current Ratelette read-only Speculoos milestone after the safety/approval/read-only-contract snapshot was promoted to `main`.

## Context

PR #51 promoted `dev` to `main` after the approved train through PR-024. The repo metadata still pointed at PR-024 as the active task, so the next task needs a clean metadata state before starting.

## Acceptance

- `.speculoos/manifest.yaml` reports no active canonical task.
- GitHub surface metadata reports no active issue or pull request.
- PR-024 task metadata records PR #50 and the PR #51 promotion.
- Ratelette remains read-only and planning-only.

## Out Of Scope

- Provider writes.
- An `apply` command.
- Live provider calls.
- Real Le Reubell provider payloads or private report outputs.

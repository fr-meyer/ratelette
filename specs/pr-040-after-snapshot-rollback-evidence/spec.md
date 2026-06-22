# PR-040 Spec: After-Snapshot And Rollback Evidence

## Goal

Add a local evidence report that proves what changed after a future live apply by comparing a plan, before-state file, and after-snapshot/readback file.

## Requirements

- The report must compare planned target prices against local after-snapshot state.
- The report must preserve local before-state evidence for each planned date.
- The report must classify each date as verified, mismatched, missing-before, or missing-after.
- The report must emit manual rollback instructions based on previous-state evidence.
- The report must keep `writes_enabled=false` and `provider_writes_enabled=false`.

## Non-Goals

- Do not call provider read or write APIs.
- Do not read or store provider credentials.
- Do not execute rollback.
- Do not approve or run a production pilot.

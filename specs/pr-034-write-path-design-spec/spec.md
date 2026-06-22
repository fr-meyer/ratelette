# PR-034 Spec - Write-Path Design Spec Only

## Objective

Document the future provider write/apply architecture without adding executable write behavior.

## Context

Ratelette now supports private read-only refresh, evidence capture, range generation, strategy adjustment, report packs, approval export, and a daily workflow manifest. Before any write-capable implementation, the write path needs an explicit design and approval-gate document.

## Acceptance

- Add a write-path design document.
- Define gates for future write-capable provider adapters.
- Define dry-run, after-snapshot, rollback evidence, and pilot requirements.
- Keep runtime behavior read-only.
- Preserve the existing no-apply/no-provider-writes behavior.

## Out Of Scope

- Apply command.
- Provider writer code.
- Live write credentials.
- Production pilot.

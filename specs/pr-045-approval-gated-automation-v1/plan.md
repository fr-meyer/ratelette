# PR-045 Plan

1. Add an operator workflow module that exposes three deterministic CLI modes:
   `prepare`, `apply-approved`, and `check-sync`.
2. Define durable private artifact schemas for:
   - tip intake rows;
   - approval package;
   - approved write execution;
   - aggregate readback;
   - delayed propagation check.
3. Implement `prepare` against the current proven manual recipe:
   - ingest screenshot-backed tip CSV rows;
   - deduplicate by date;
   - refresh PriceLabs and Nowistay read-only preflight evidence;
   - detect true blockers;
   - preserve warning-only floor/max/delta flags;
   - generate an approval request with every date needing change.
4. Implement `apply-approved` as a full approved-set runner:
   - require exact plan hash and approval metadata;
   - revalidate listing/property/date scope;
   - write PriceLabs only;
   - split provider requests internally when needed;
   - never treat chunk size as a total date cap;
   - attempt every approved date still needing change;
   - produce per-chunk and aggregate immediate stored-override readback.
5. Implement `check-sync` as read-only:
   - compare approved targets to PriceLabs stored overrides;
   - compare approved targets to PriceLabs effective prices;
   - compare approved targets to Nowistay ARI;
   - classify synced, pending, superseded, unavailable/booked, and mismatch states.
6. Add OpenClaw scheduling integration as thin orchestration around the CLI, only
   after the command surface is testable:
   - daily read-only digest/check;
   - one-shot delayed propagation checks after writes;
   - optional prepare job if a stable tip queue exists;
   - no unattended daily write cron in v1.
7. Add docs for the CLI/OpenClaw responsibility split, operator workflow, approval wording, artifact layout, failure modes, and manual recovery boundaries.
8. Add tests with synthetic fixtures:
   - all approved dates are attempted even when more than one provider chunk is required;
   - below-floor and above-max tips are included with warnings;
   - true blockers are held;
   - no Nowistay/Airbnb direct write or restriction fields can appear;
   - delayed sync checks are read-only;
   - partial chunk failure reports exact remaining/pending dates.
9. Validate with unit tests, compile checks, diff check, and Speculoos validation.

## Suggested Implementation Slices

### Slice A: Local Operator Plan Artifacts

Build schemas/renderers and `prepare` mode using synthetic and private CSV fixtures. No provider writes.

### Slice B: Approved-Set Writer Runner

Wire existing PriceLabs writer machinery into `apply-approved`, with full-set chunk orchestration and aggregate readback. Tests use fake transports only.

### Slice C: Sync Checker and Scheduler Hooks

Add `check-sync` output normalization and OpenClaw cron request artifacts for read-only daily and delayed checks. Do not install live cron until Franck approves the exact schedule.

The cron hooks should call Ratelette CLI commands and report their JSON/Markdown
artifacts. They should not carry pricing logic in the cron prompt.

Implemented scheduler-hook artifact shape:

- `ratelette workflow --operator-scheduler-requests`
- daily monitor draft: OpenClaw cron `kind=cron`, stable
  `session:ratelette-sync-monitor`, `payload.kind=agentTurn`, no model override
- delayed post-write drafts: OpenClaw one-shot `kind=at`, `sessionTarget=isolated`,
  `deleteAfterRun=true`
- stale one-shot delayed checks are omitted from generated packages, and
  readiness validation rejects any stale one-shot that remains in a draft
- output files: package JSON, one daily monitor cron-request JSON, future-only
  delayed cron-request JSON files, and a Markdown review summary
- all drafts keep `cron_install_enabled=false`, `provider_writes_enabled=false`,
  and `cron_jobs_created=0`
- installability is marked only when every step is executable by cron:
  `ratelette-command` steps must carry commands, and Nowistay is represented by
  an explicit read-only tool contract that produces raw ARI JSON before
  `ratelette snapshot --nowistay-export` normalizes `nowistay-state.json`
- scheduler packages require `ratelette.plan_envelope/v1`; legacy/manual plan
  JSON must be converted before scheduling

### Slice D: Live Pilot

After code review and tests, run one live approval-gated pilot on real Airbnb tip evidence. The pilot must use the exact approved plan and verify every approved date.

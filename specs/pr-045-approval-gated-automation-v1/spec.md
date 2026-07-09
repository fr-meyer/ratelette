# PR-045 Spec: Approval-Gated Automation v1

## Goal

Define the first Ratelette automation lane for Le Reubell: auto-check, auto-prepare, human-approve, auto-write all approved PriceLabs dates, auto-verify, and auto-follow up with read-only propagation checks.

The first write-capable automation must not be autonomous pricing. It may execute writes automatically only after Franck has approved an exact plan/hash/date-price scope.

## Requirements

- Provide one operator workflow with three explicit modes:
  - `prepare`: ingest Airbnb tip rows, refresh preflight evidence, build an approval package, and stop before provider writes.
  - `apply-approved`: execute an approved PriceLabs-only write plan and verify stored overrides immediately.
  - `check-sync`: run read-only PriceLabs effective-price and Nowistay ARI propagation checks.
- Treat screenshot-backed Airbnb tips as the strongest date-level target evidence.
- Deduplicate tips by stay date, with the latest accepted screenshot-backed evidence winning unless there is duplicate ambiguity that needs review.
- Include every date needing change in the approval package unless a true blocker applies.
- Preserve warning semantics:
  - below local floor is a warning, not a blocker;
  - above local max is a warning, not a blocker;
  - large deltas are warnings, not silent exclusions.
- Preserve true blocker semantics:
  - wrong listing or property;
  - booked, blocked, or unsellable target date;
  - stale or mismatched source evidence;
  - ambiguous duplicate date evidence;
  - missing provider row;
  - failed preflight or writer validation.
- Require explicit approval before `apply-approved`:
  - exact plan ID and hash;
  - exact listing/property scope;
  - exact date-price list;
  - approver identity;
  - approval reference and timestamp.
- `apply-approved` must attempt every approved date that still needs change.
- Internal PriceLabs request chunking is allowed, but it must not cap the total approved date set. If 43 approved dates need changes, the runner must attempt 43 writes, split into safe chunks as needed.
- Immediate readback must verify stored PriceLabs overrides for every approved date and produce aggregate totals:
  - approved;
  - attempted;
  - written;
  - verified;
  - failed;
  - held or skipped with reason.
- Delayed propagation checks must be read-only and compare latest approved targets against:
  - PriceLabs effective `listing_prices.price`;
  - PriceLabs stored fixed overrides;
  - Nowistay ARI rates.
- Scheduler request packages must be readiness-validated before install:
  - reject stale one-shot `at` schedules;
  - reject external-input placeholders;
  - reject non-`ratelette.plan_envelope/v1` plans unless converted first;
  - mark a package installable only when every step is executable by cron.
- Nowistay read-only scheduler steps must use an explicit contract for the
  allowed read operation and tool, write raw ARI JSON to the declared private
  path, then normalize it to `nowistay-state.json` through Ratelette.
- The scheduled pieces for v1 are read-only daily digest/checks and one-shot delayed post-write checks. A daily unattended write cron is out of scope for v1.

## Non-Goals

- Do not automate Airbnb tip discovery or browser screenshot capture in v1.
- Do not write Nowistay.
- Do not write Airbnb directly.
- Do not change availability, min-stay, stop-sell, CTA, CTD, restrictions, channel settings, bookings, or guest messaging.
- Do not autonomously approve new prices.
- Do not add rollback/delete/recreate automation.
- Do not store provider secrets or raw private evidence in git.
- Do not make a public release or publication change.

## Operator Contract

## Responsibility Split

Ratelette owns the pricing domain logic and provider safety boundary. OpenClaw
owns scheduling, chat-facing approvals, reminders, and reporting.

Ratelette CLI responsibilities:

- normalize tip inputs and provider evidence;
- decide warnings versus blockers from explicit rules;
- build approval packages and stable hashes;
- refuse unapproved writes;
- execute approved PriceLabs-only writes;
- verify stored overrides and read-only downstream state;
- write private machine-readable artifacts.

OpenClaw cron / agent responsibilities:

- run scheduled read-only checks;
- run one-shot delayed propagation checks after a write;
- notify Franck with compact summaries and exceptions;
- create a queued `apply-approved` run only after explicit approval exists;
- keep provider secrets in approved SecretRef/environment paths;
- avoid embedding pricing decisions inside free-form cron prompts.

Cron should orchestrate Ratelette CLI commands and summarize their artifacts. It
should not reimplement pricing policy, parse provider payloads ad hoc, or decide
new prices on its own.

### Prepare

Inputs:

- Airbnb tip CSV or stable private evidence manifest;
- listing ID and property ID;
- run ID and private work directory;
- fresh PriceLabs read-only snapshot;
- fresh Nowistay read-only ARI/property/booking evidence;
- local pricing ranges and strategy inputs.

Outputs:

- normalized tip rows;
- preflight validation report;
- approval request;
- plan JSON and SHA-256;
- writer validation summary;
- compact run summary.

### Apply-Approved

Inputs:

- approved plan JSON and hash;
- approval ledger/reference;
- exact approved date-price set;
- fresh pre-write PriceLabs/Nowistay evidence;
- PriceLabs writer credentials from environment/SecretRef only.

Behavior:

- revalidate exact scope before writing;
- split internally into PriceLabs-safe chunks if needed;
- write PriceLabs fixed final prices only for approved screenshot-backed targets or explicit owner exceptions;
- write min/max fields when the approved plan includes them;
- omit all non-approved dates;
- continue through chunks unless a hard safety failure requires stopping.

Outputs:

- per-chunk write results;
- per-chunk readback verification;
- aggregate execution summary;
- post-write target readback CSV;
- delayed sync-check schedule/request artifacts.

### Check-Sync

Inputs:

- latest approved target ledger or explicit target CSV;
- PriceLabs read-only snapshot;
- Nowistay read-only ARI evidence.

Outputs:

- PriceLabs stored-override check;
- PriceLabs effective-price check;
- Nowistay ARI check;
- compact summary with `synced`, `pending`, `superseded`, `booked_or_unavailable`, and `mismatch` classifications.

## Scheduling Model

- Daily monitor: read-only `check-sync` / digest once or twice per day.
- Post-write follow-up: one-shot read-only checks around `+30m`, `+2h`, and next morning if still pending.
- Prepare automation: optional v1 only when there is a stable private tip input queue.
- Write runner: queued after explicit approval, not a periodic autonomous cron.
- Local scheduler drafts are generated with `ratelette workflow --operator-scheduler-requests`.
  The drafts are OpenClaw cron `add`-shaped artifacts with `cron_install_enabled=false`;
  they are not live cron jobs until Franck approves a separate install step.
- Drafts include an installability/readiness report. Stale `+30m` or `+2h`
  one-shot checks are not emitted once their scheduled time has passed; only
  future delayed checks remain.
- Nowistay export is cron-runnable as a read-only contract:
  `nowistay__get_calendar_ari` for the plan date window, no generic gateway
  invocation, no Nowistay write tools, then `ratelette snapshot
  --nowistay-export` produces normalized `nowistay-state.json`.

## Safety Boundary

Ratelette remains the only write path. The v1 write runner may write PriceLabs only, for the exact approved full set, and must report all provider writes and non-writes. Any Nowistay, Airbnb direct, availability, min-stay, stop-sell, CTA, CTD, restriction, booking, or rollback behavior requires a separate explicitly approved task.

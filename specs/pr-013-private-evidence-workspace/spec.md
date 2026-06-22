# PR-013 Spec - Private Evidence Workspace

## Objective

Let Ratelette generate read-only reports from private local evidence files without committing real operational source data.

## User Need

Ratelette needs to use real PriceLabs, Airbnb, Nowistay, and manual pricing evidence during local analysis, but the repository must remain safe to publish privately and eventually sanitize. Real exports, screenshots, listing identifiers, guest data, and provider payloads should stay in ignored private locations.

## Acceptance Criteria

- Private evidence workspace folders are ignored by git.
- A JSON manifest describes local range, current-price, and Airbnb-tip files.
- Manifest file paths resolve relative to the manifest location.
- Range CSV/JSON, current-price CSV/JSON, and Airbnb-tip CSV/JSON inputs can be loaded into existing models.
- `ratelette analyze --evidence-manifest ...` can render summary, price comparison, and Airbnb reconciliation reports.
- Stale range evidence is flagged in comparison reports instead of preventing the report.
- Tests use synthetic fixtures only.
- No provider write code is added.

## Out Of Scope

- Live provider fetching.
- PriceLabs, Nowistay, or Airbnb writes.
- Committing real Le Reubell data.
- Storing screenshot files in git.
- Persistent approval workflow storage.

# PR-030 Spec - Booking History, ADR, and Occupancy Import

## Objective

Add a read-only importer for private booking-history evidence so Ratelette can use ADR, revenue, and occupancy context in later range-generation work.

## Context

Ratelette already handles current prices, local ranges, Airbnb price tips, and provider refresh snapshots. The missing evidence layer is historical booking performance: booked nights, available nights, blocked nights, revenue, and ADR.

## Acceptance

- Import booking-history CSV and JSON files from private local storage.
- Normalize rows into stay-date records with occupancy status, nights, ADR, revenue, source, evidence reference, and observed timestamp.
- Derive missing ADR or revenue for booked rows when nights and the other value are present.
- Reject non-booked rows that include ADR or revenue.
- Reject guest/private fields such as names, emails, phone numbers, messages, or addresses.
- Expose booking-history files through the private evidence workspace.
- Add `ratelette analyze --report booking-history` for a read-only summary.

## Out Of Scope

- Provider writes.
- Booking platform API calls.
- Guest data storage.
- Real Le Reubell booking exports in git.
- Any `apply` command.

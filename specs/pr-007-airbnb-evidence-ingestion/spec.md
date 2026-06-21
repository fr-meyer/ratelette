# PR-007 Spec - Airbnb Evidence Ingestion

## Objective

Add a safe ingestion path for date-level Airbnb price-tip evidence without live browser automation.

## User Need

Airbnb price tips are important target anchors when they fall inside a date's local min/max range. Since no reliable API surface is confirmed, Ratelette needs a structured way to ingest evidence from manual screenshots or browser-produced CSV output.

## Acceptance Criteria

- CSV parser accepts date-level evidence rows.
- `date` is required.
- `price_tip` is optional but must be numeric when present.
- Currency is normalized to uppercase three-letter codes.
- Screenshot references are metadata only.
- Snapshot output is versioned.

## Out Of Scope

- Airbnb login or browser automation.
- Screenshot OCR.
- Screenshot storage in git.
- Airbnb setting writes.
- Guest messaging.

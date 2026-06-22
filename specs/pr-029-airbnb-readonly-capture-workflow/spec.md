# PR-029 Spec - Airbnb Read-Only Evidence Capture Workflow

## Objective

Add a read-only workflow for preparing Airbnb price-tip evidence captures without logging in, scraping, OCRing, or writing to Airbnb.

## Context

Ratelette already ingests Airbnb price-tip evidence from CSV/JSON rows. The missing operational piece is a repeatable way to prepare a private capture template for a set of stay dates, so manual screenshots or browser-side exports can fill in price tips later.

## Acceptance

- `ratelette snapshot --airbnb-capture-workflow` generates a read-only workflow manifest.
- The command supports repeated `--date` values and `--start-date` / `--end-date` windows.
- The command can write an Airbnb price-tip CSV template to a private path.
- The CSV template is accepted by the existing Airbnb evidence parser.
- Screenshot references are metadata only.
- The workflow states that browser automation, OCR, provider writes, and screenshot storage in git are disabled.

## Out Of Scope

- Airbnb browser automation.
- Airbnb API integration.
- Screenshot OCR.
- Airbnb settings writes.
- Guest messaging.
- Real screenshots or listing identifiers in git.

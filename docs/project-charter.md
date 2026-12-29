# Ratelette Project Charter

## Mission

Ratelette helps manage short-term-rental pricing safely by combining PriceLabs, Nowistay, Airbnb UI evidence, booking history, and owner strategy into reviewable per-date pricing ranges.

## MVP Objective

For each open or sellable calendar date, Ratelette should maintain:

- `local_min`: lowest acceptable pre-discount nightly rate;
- `target`: preferred price zone when evidence supports one;
- `local_max`: upper bound beyond which the listing may become uncompetitive;
- evidence and confidence notes explaining the range.

The global minimum is a safety rail. Date-level local ranges carry the real pricing logic.

## Primary Signals

- PriceLabs current prices, recommended prices, min stay, pricing reasons, neighborhood data, and pricing logs.
- Nowistay ARI/calendar state, availability, min stay, rates, stop-sell, CTA/CTD, and channel settings.
- Airbnb price tips and guest-side discount behavior from screenshots or browser automation.
- Actual booking history, ADR, open nights, occupancy, booking window, stay length, and revenue.
- Operating constraints: fixed costs, concierge commission, cleaning pass-through, event risk, owner reserve, and seasonal strategy.

## Airbnb Price-Tip Rule

When Airbnb exposes a price tip for a date:

- if the tip is inside `local_min` / `local_max`, use it as a target anchor;
- if the tip is below `local_min`, flag a visibility-vs-floor conflict;
- if the tip is above `local_max`, flag a market-model disagreement;
- if Airbnb, PriceLabs, and booking history disagree, produce a review reason instead of silently averaging them.

## Non-Goals For The First Tasks

- No live API writes.
- No autonomous price changes.
- No raw production data committed to this repository.
- No dependence on Airbnb trademarked naming.
- No hidden secrets or API keys in repo files, memory notes, or logs.

## Sharing and licensing

Keep operational materials private. Share only reviewed, sanitized code,
documentation and fictional examples. See the [license notice](../NOTICE.md)
for rights and restrictions.

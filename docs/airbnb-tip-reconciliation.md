# Airbnb Price-Tip Reconciliation

Ratelette compares saved Airbnb tips with local ranges for the same date.

- A tip needs a matching range and an explicit matching currency to become a `candidate-target`.
- Tips below `local_min` or above `local_max` remain candidates with the `below-floor` or `above-max` flag.
- Missing ranges and currency conflicts result in `needs-review`. A current price in a different currency also blocks a recommendation. Ratelette never converts these amounts.

When several screenshot-backed tips exist for the same stay date, the newest
captured tip is the active decision point for that date. A newer Airbnb tip may
supersede an older screenshot-backed target or fixed PriceLabs override for the
same date, but only through the same preview, preflight, explicit approval, and
readback workflow. Recommendations and operator previews compare capture
times as instants. They hold conflicting tips tied at the latest instant.
Older tips remain historical evidence even if the newest one already
matches the current price or is on hold.

`fixed-tip-already-set` means PriceLabs already matches the latest Airbnb tip
selected for that date. If PriceLabs matches an older tip but a newer screenshot
shows a different value, the date is still a fixed-tip candidate, not already
set.

The reconciliation report uses `ratelette.airbnb_tip_reconciliation/v1`
and sets `auto_follow_enabled` to false. Eligible screenshot-backed tips
take priority in the proposed plan. Unattended provider writes stay disabled.

This layer consumes already-captured evidence rows. It does not automate Airbnb, store screenshots in git, edit Airbnb settings, or write to any provider.

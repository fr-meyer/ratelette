# Airbnb Price-Tip Reconciliation

Airbnb price-tip evidence can be reconciled against local ranges:

- any screenshot-backed tip with a matching range becomes `candidate-target`;
- tips below `local_min` carry the `below-floor` review flag but remain the candidate target;
- tips above `local_max` carry the `above-max` review flag but remain the candidate target;
- tips without a matching local range become `needs-review`.

When several screenshot-backed tips exist for the same stay date, the newest
captured tip is the active decision point for that date. A newer Airbnb tip may
supersede an older screenshot-backed target or fixed PriceLabs override for the
same date, but only through the same preview, preflight, explicit approval, and
readback workflow. Older tips remain historical evidence; they must not be
re-applied over fresher screenshot evidence.

`fixed-tip-already-set` means PriceLabs already matches the latest Airbnb tip
selected for that date. If PriceLabs matches an older tip but a newer screenshot
shows a different value, the date is still a fixed-tip candidate, not already
set.

The reconciliation report is versioned as `ratelette.airbnb_tip_reconciliation/v1` and includes `auto_follow_enabled: false`. That flag means Ratelette must not perform unattended provider writes. It does not suppress the planning rule: screenshot-backed Airbnb tips are the strongest date-level price objective and should feed the reviewed plan automatically.

This layer consumes already-captured evidence rows. It does not automate Airbnb, store screenshots in git, edit Airbnb settings, or write to any provider.

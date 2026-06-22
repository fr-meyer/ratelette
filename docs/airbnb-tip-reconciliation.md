# Airbnb Price-Tip Reconciliation

Airbnb price-tip evidence can be reconciled against local ranges:

- tips inside `local_min` and `local_max` become `candidate-target`;
- tips below `local_min` are `conflict` with `below-floor`;
- tips above `local_max` are `conflict` with `above-max`;
- tips without a matching local range become `needs-review`.

The reconciliation report is versioned as `ratelette.airbnb_tip_reconciliation/v1` and includes `auto_follow_enabled: false`. Ratelette must not automatically follow Airbnb tips at this stage.

This layer consumes already-captured evidence rows. It does not automate Airbnb, store screenshots in git, edit Airbnb settings, or write to any provider.

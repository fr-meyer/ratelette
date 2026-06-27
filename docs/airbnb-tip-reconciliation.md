# Airbnb Price-Tip Reconciliation

Airbnb price-tip evidence can be reconciled against local ranges:

- any screenshot-backed tip with a matching range becomes `candidate-target`;
- tips below `local_min` carry the `below-floor` review flag but remain the candidate target;
- tips above `local_max` carry the `above-max` review flag but remain the candidate target;
- tips without a matching local range become `needs-review`.

The reconciliation report is versioned as `ratelette.airbnb_tip_reconciliation/v1` and includes `auto_follow_enabled: false`. That flag means Ratelette must not perform unattended provider writes. It does not suppress the planning rule: screenshot-backed Airbnb tips are the strongest date-level price objective and should feed the reviewed plan automatically.

This layer consumes already-captured evidence rows. It does not automate Airbnb, store screenshots in git, edit Airbnb settings, or write to any provider.

# Recommendation Plans

Ratelette can turn read-only comparison reports and Airbnb tip reconciliation into a review-only plan envelope.

The recommendation layer is deliberately conservative:

- if the current price is below `local_min`, recommend raising to `local_min`;
- if the current price is above `local_max`, recommend lowering to `local_max`;
- if an Airbnb tip is inside the local range, use it as the recommended target;
- if an Airbnb tip is below `local_min` or above `local_max`, keep it as a conflict and do not follow it.

Generate a plan from a private evidence workspace:

```bash
ratelette plan --evidence-manifest private/example-lodge/manifest.json
ratelette plan --evidence-manifest private/example-lodge/manifest.json --format json
```

Plans remain `review-only` and `writes_enabled=false`. `ratelette apply` can only generate disabled local dry-run artifacts; there is still no provider write path.

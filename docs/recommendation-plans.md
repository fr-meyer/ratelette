# Recommendation Plans

Ratelette can turn read-only comparison reports and Airbnb tip reconciliation into a review-only plan envelope.

The recommendation layer is deliberately conservative:

- if the current price is below `local_min`, recommend raising to `local_min`;
- if the current price is above `local_max`, recommend lowering to `local_max`;
- if screenshot-backed Airbnb tip evidence exists, use the tip as the recommended date objective;
- if the tip is below `local_min`, recommend the tip and lower the proposed min enough to contain it during the approved write;
- if the tip is above `local_max`, recommend the tip and raise the proposed max enough to contain it during the approved write.

Local-range recommendations are review signals, not automatic permission to set
a fixed PriceLabs New Final Price. Without date-level Airbnb tip evidence,
similarly strong guest-side evidence, or an explicit owner exception, the
provider write path must use local min/max bounds only and leave the DSO `price`
field unset.

Generate a plan from a private evidence workspace:

```bash
ratelette plan --evidence-manifest private/example-lodge/manifest.json
ratelette plan --evidence-manifest private/example-lodge/manifest.json --format json
```

Plans remain `review-only` with `writes_enabled=false`. The [local apply modes](write-path-design.md) can preview a request or validate evidence without changing provider state.
